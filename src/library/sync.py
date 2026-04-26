"""Background sync of progress + annotations to Jellyfin.

Jellyfin doesn't have a first-class API for arbitrary annotation storage, so
we map our state to features that exist:

* `PlayedPercentage` on `UserData` -> overall reading progress
* Highlights/bookmarks/notes are mirrored as `UserItems/{id}/UserData`
  custom rating notes when possible, but primarily kept locally. We push a
  JSON blob into the user's `DisplayPreferences` namespace
  ("finlit.annotations.<book_id>") so other Finlit clients can pull it back
  down. This is best-effort: failures don't block reading.
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Iterable

from ..jellyfin.client import JellyfinClient
from .database import Database
from .models import Bookmark, Highlight, ReadingProgress

log = logging.getLogger(__name__)


class SyncEngine:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._client: JellyfinClient | None = None
        self._lock = threading.Lock()

    def attach(self, client: JellyfinClient | None) -> None:
        self._client = client

    def schedule(self) -> None:
        thread = threading.Thread(target=self._run, name="finlit-sync", daemon=True)
        thread.start()

    def _run(self) -> None:
        if self._client is None:
            return
        with self._lock:
            try:
                self._sync_progress()
                self._sync_annotations()
            except Exception:
                log.exception("Sync failed")

    def _sync_progress(self) -> None:
        for entry in self.db.unsynced_progress():
            try:
                self._client.update_user_data(entry.book_id, played_percentage=entry.overall_percent)
                # Convert percent into rough position-ticks (assume 1 hour book per chapter).
                ticks = int(entry.overall_percent * 6_000_000_000 / 100)
                self._client.report_progress(entry.book_id, ticks, is_paused=True)
                self.db.mark_progress_synced(entry.book_id)
            except Exception:
                log.exception("Failed to sync progress for %s", entry.book_id)

    def _sync_annotations(self) -> None:
        unsynced_h = self.db.unsynced_highlights()
        unsynced_b = self.db.unsynced_bookmarks()
        if not unsynced_h and not unsynced_b:
            return
        # Group by book_id and ship a single payload per book to DisplayPreferences.
        per_book: dict[str, dict] = {}
        for h in unsynced_h:
            per_book.setdefault(h.book_id, {"highlights": [], "bookmarks": []})["highlights"].append(self._h_dict(h))
        for b in unsynced_b:
            per_book.setdefault(b.book_id, {"highlights": [], "bookmarks": []})["bookmarks"].append(self._b_dict(b))
        for book_id, payload in per_book.items():
            try:
                self._push_display_prefs(book_id, payload)
                for h in unsynced_h:
                    if h.book_id == book_id:
                        self.db.mark_highlight_synced(h.id)
                for b in unsynced_b:
                    if b.book_id == book_id:
                        self.db.mark_bookmark_synced(b.id)
            except Exception:
                log.exception("Failed to sync annotations for %s", book_id)

    def _push_display_prefs(self, book_id: str, payload: dict) -> None:
        if self._client is None or not self._client.user_id:
            return
        from urllib.parse import urljoin
        url = urljoin(
            self._client.base_url + "/",
            f"DisplayPreferences/finlit.annotations.{book_id}"
            f"?userId={self._client.user_id}&client=finlit",
        )
        body = {
            "Id": f"finlit.annotations.{book_id}",
            "ViewType": "finlit",
            "Client": "finlit",
            "CustomPrefs": {"payload": json.dumps(payload, separators=(",", ":"))},
        }
        self._client.session.post(url, json=body, timeout=15).raise_for_status()

    @staticmethod
    def _h_dict(h: Highlight) -> dict:
        return {
            "id": h.id,
            "chapter": h.chapter_index,
            "startPath": h.start_path,
            "startOffset": h.start_offset,
            "endPath": h.end_path,
            "endOffset": h.end_offset,
            "text": h.text,
            "color": h.color,
            "note": h.note,
            "createdAt": h.created_at,
            "updatedAt": h.updated_at,
        }

    @staticmethod
    def _b_dict(b: Bookmark) -> dict:
        return {
            "id": b.id,
            "chapter": b.chapter_index,
            "scrollY": b.scroll_y,
            "anchorPath": b.anchor_path,
            "label": b.label,
            "createdAt": b.created_at,
        }

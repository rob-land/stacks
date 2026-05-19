"""Reading-session tracker.

Owns the lifecycle of a single in-flight `ReadingSession` and ticks its
`active_seconds` forward while the reader is actually being looked at. The
"active" predicate is supplied by the caller — we don't import the window
here so this stays unit-testable.

Persistence is upsert-per-tick: the session row is written when the session
opens and rewritten every ~15 s thereafter, so even an abrupt process exit
loses at most the last tick of progress.

Sync hook: the row carries a `synced` flag that `SyncEngine` can flip after
pushing to Jellyfin in a future revision. Nothing on the local side reads it.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, Optional

from gi.repository import GLib

from .database import Database
from .models import ReadingSession, _local_day_iso

log = logging.getLogger(__name__)

TICK_INTERVAL_SECONDS = 15
# Cap a single tick's increment so a delayed timer (laptop sleep, debugger
# pause) doesn't dump an hour of "active reading" onto the session.
MAX_TICK_INCREMENT_SECONDS = TICK_INTERVAL_SECONDS * 2


class SessionTracker:
    def __init__(self, db: Database, is_active: Callable[[], bool]) -> None:
        self.db = db
        self._is_active = is_active
        self._session: Optional[ReadingSession] = None
        self._last_tick: float = 0.0
        self._timer_id: int = 0

    def set_active_predicate(self, is_active: Callable[[], bool]) -> None:
        """Replace the predicate used to gate `active_seconds` accumulation."""
        self._is_active = is_active

    # Lifecycle --------------------------------------------------------------

    def start(self, book_id: str) -> None:
        if self._session is not None:
            if self._session.book_id == book_id:
                return
            self.end()
        now = time.time()
        self._session = ReadingSession.new(book_id, now)
        self._last_tick = now
        self.db.upsert_session(self._session)
        if self._timer_id == 0:
            self._timer_id = GLib.timeout_add_seconds(
                TICK_INTERVAL_SECONDS, self._on_timer
            )
        log.debug("session start: book=%s id=%s", book_id, self._session.id)

    def end(self) -> None:
        if self._session is None:
            self._cancel_timer()
            return
        self._tick(time.time())
        log.debug(
            "session end: book=%s id=%s active=%.1fs",
            self._session.book_id, self._session.id, self._session.active_seconds,
        )
        self._session = None
        self._cancel_timer()

    # Internal ---------------------------------------------------------------

    def _on_timer(self) -> bool:
        if self._session is None:
            self._timer_id = 0
            return False
        self._tick(time.time())
        return True

    def _tick(self, now: float) -> None:
        if self._session is None:
            return
        dt = now - self._last_tick
        self._last_tick = now
        if dt <= 0:
            return
        if self._is_active():
            self._session.active_seconds += min(dt, MAX_TICK_INCREMENT_SECONDS)
        self._session.ended_at = now
        # Roll over to a new session if the day flipped mid-read — keeps the
        # per-day aggregation simple and avoids a session being attributed to
        # the wrong calendar date if someone reads through midnight.
        new_day = _local_day_iso(now)
        if new_day != self._session.day_iso:
            self.db.upsert_session(self._session)
            book_id = self._session.book_id
            self._session = ReadingSession.new(book_id, now)
            self.db.upsert_session(self._session)
            return
        self.db.upsert_session(self._session)

    def _cancel_timer(self) -> None:
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0

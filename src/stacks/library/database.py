"""SQLite-backed storage for book metadata, progress and annotations."""
from __future__ import annotations

import os
import sqlite3
import threading
from typing import Any, Iterable, List, Optional

from .models import Bookmark, Highlight, LocalBook, ReadingProgress, ReadingSession


def _row_value(row: sqlite3.Row, key: str, default: Any) -> Any:
    try:
        value = row[key]
    except (IndexError, KeyError):
        return default
    return value if value is not None else default

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    item_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    authors TEXT NOT NULL,
    series TEXT,
    overview TEXT,
    file_format TEXT,
    file_path TEXT,
    cover_path TEXT,
    server_url TEXT,
    progress REAL NOT NULL DEFAULT 0,
    downloaded INTEGER NOT NULL DEFAULT 0,
    last_opened_at REAL NOT NULL DEFAULT 0,
    sort_title TEXT NOT NULL DEFAULT '',
    cover_url TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS progress (
    book_id TEXT PRIMARY KEY,
    chapter_index INTEGER NOT NULL,
    chapter_percent REAL NOT NULL,
    overall_percent REAL NOT NULL,
    updated_at REAL NOT NULL,
    synced INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS highlights (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL,
    chapter_index INTEGER NOT NULL,
    start_path TEXT NOT NULL,
    start_offset INTEGER NOT NULL,
    end_path TEXT NOT NULL,
    end_offset INTEGER NOT NULL,
    text TEXT NOT NULL,
    color TEXT NOT NULL,
    note TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    synced INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_highlights_book ON highlights(book_id);

CREATE TABLE IF NOT EXISTS bookmarks (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL,
    chapter_index INTEGER NOT NULL,
    scroll_y INTEGER NOT NULL,
    anchor_path TEXT NOT NULL,
    label TEXT NOT NULL,
    created_at REAL NOT NULL,
    synced INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_bookmarks_book ON bookmarks(book_id);

CREATE TABLE IF NOT EXISTS reading_sessions (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL,
    day_iso TEXT NOT NULL,
    started_at REAL NOT NULL,
    ended_at REAL NOT NULL,
    active_seconds REAL NOT NULL DEFAULT 0,
    synced INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sessions_book ON reading_sessions(book_id);
CREATE INDEX IF NOT EXISTS idx_sessions_day ON reading_sessions(day_iso);
"""


class Database:
    def __init__(self, path: str) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        existing = {row["name"] for row in self._conn.execute("PRAGMA table_info(books)")}
        for column, ddl in (
            ("sort_title", "ALTER TABLE books ADD COLUMN sort_title TEXT NOT NULL DEFAULT ''"),
            ("cover_url",  "ALTER TABLE books ADD COLUMN cover_url TEXT NOT NULL DEFAULT ''"),
        ):
            if column not in existing:
                self._conn.execute(ddl)
        self._conn.commit()

    # Generic helpers ----------------------------------------------------------------

    def _execute(self, sql: str, params: Iterable = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, tuple(params))
            self._conn.commit()
            return cur

    def _query(self, sql: str, params: Iterable = ()) -> List[sqlite3.Row]:
        with self._lock:
            cur = self._conn.execute(sql, tuple(params))
            return cur.fetchall()

    # Books --------------------------------------------------------------------------

    def upsert_book(self, book: LocalBook) -> None:
        self._execute(
            """
            INSERT INTO books (item_id, title, authors, series, overview, file_format,
                               file_path, cover_path, server_url, progress, downloaded,
                               last_opened_at, sort_title, cover_url)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(item_id) DO UPDATE SET
              title=excluded.title,
              authors=excluded.authors,
              series=excluded.series,
              overview=excluded.overview,
              file_format=excluded.file_format,
              file_path=excluded.file_path,
              cover_path=excluded.cover_path,
              server_url=excluded.server_url,
              progress=COALESCE(excluded.progress, books.progress),
              downloaded=excluded.downloaded,
              sort_title=excluded.sort_title,
              cover_url=excluded.cover_url
            """,
            (
                book.item_id,
                book.title,
                "\n".join(book.authors),
                book.series,
                book.overview,
                book.file_format,
                book.file_path,
                book.cover_path,
                book.server_url,
                book.progress,
                int(book.downloaded),
                book.last_opened_at,
                book.sort_title,
                book.cover_url or "",
            ),
        )

    def update_book_paths(self, item_id: str, *, file_path: Optional[str] = None,
                          cover_path: Optional[str] = None, downloaded: Optional[bool] = None) -> None:
        sets, vals = [], []
        if file_path is not None:
            sets.append("file_path = ?"); vals.append(file_path)
        if cover_path is not None:
            sets.append("cover_path = ?"); vals.append(cover_path)
        if downloaded is not None:
            sets.append("downloaded = ?"); vals.append(int(downloaded))
        if not sets:
            return
        vals.append(item_id)
        self._execute(f"UPDATE books SET {', '.join(sets)} WHERE item_id = ?", vals)

    def all_books(self) -> List[LocalBook]:
        return [self._row_to_book(r) for r in self._query("SELECT * FROM books ORDER BY title")]

    def get_book(self, item_id: str) -> Optional[LocalBook]:
        rows = self._query("SELECT * FROM books WHERE item_id = ?", (item_id,))
        return self._row_to_book(rows[0]) if rows else None

    def touch_book(self, item_id: str, ts: float) -> None:
        self._execute("UPDATE books SET last_opened_at = ? WHERE item_id = ?", (ts, item_id))

    @staticmethod
    def _row_to_book(row: sqlite3.Row) -> LocalBook:
        return LocalBook(
            item_id=row["item_id"],
            title=row["title"],
            authors=[a for a in (row["authors"] or "").split("\n") if a],
            series=row["series"] or "",
            overview=row["overview"] or "",
            file_format=row["file_format"] or "",
            file_path=row["file_path"] or "",
            cover_path=row["cover_path"],
            server_url=row["server_url"] or "",
            progress=row["progress"] or 0.0,
            downloaded=bool(row["downloaded"]),
            last_opened_at=row["last_opened_at"] or 0.0,
            sort_title=_row_value(row, "sort_title", ""),
            cover_url=_row_value(row, "cover_url", ""),
        )

    # Progress -----------------------------------------------------------------------

    def save_progress(self, p: ReadingProgress) -> None:
        self._execute(
            """
            INSERT INTO progress (book_id, chapter_index, chapter_percent,
                                  overall_percent, updated_at, synced)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(book_id) DO UPDATE SET
              chapter_index=excluded.chapter_index,
              chapter_percent=excluded.chapter_percent,
              overall_percent=excluded.overall_percent,
              updated_at=excluded.updated_at,
              synced=excluded.synced
            """,
            (p.book_id, p.chapter_index, p.chapter_percent, p.overall_percent, p.updated_at, int(p.synced)),
        )
        self._execute(
            "UPDATE books SET progress = ? WHERE item_id = ?",
            (p.overall_percent, p.book_id),
        )

    def load_progress(self, book_id: str) -> Optional[ReadingProgress]:
        rows = self._query("SELECT * FROM progress WHERE book_id = ?", (book_id,))
        if not rows:
            return None
        r = rows[0]
        return ReadingProgress(
            book_id=r["book_id"],
            chapter_index=r["chapter_index"],
            chapter_percent=r["chapter_percent"],
            overall_percent=r["overall_percent"],
            updated_at=r["updated_at"],
            synced=bool(r["synced"]),
        )

    def unsynced_progress(self) -> List[ReadingProgress]:
        rows = self._query("SELECT * FROM progress WHERE synced = 0")
        return [
            ReadingProgress(
                book_id=r["book_id"],
                chapter_index=r["chapter_index"],
                chapter_percent=r["chapter_percent"],
                overall_percent=r["overall_percent"],
                updated_at=r["updated_at"],
            )
            for r in rows
        ]

    def mark_progress_synced(self, book_id: str) -> None:
        self._execute("UPDATE progress SET synced = 1 WHERE book_id = ?", (book_id,))

    # Highlights ---------------------------------------------------------------------

    def add_highlight(self, h: Highlight) -> None:
        self._execute(
            """
            INSERT OR REPLACE INTO highlights
            (id, book_id, chapter_index, start_path, start_offset, end_path, end_offset,
             text, color, note, created_at, updated_at, synced)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (h.id, h.book_id, h.chapter_index, h.start_path, h.start_offset, h.end_path,
             h.end_offset, h.text, h.color, h.note, h.created_at, h.updated_at, int(h.synced)),
        )

    def update_highlight_note(self, highlight_id: str, note: str, updated_at: float) -> None:
        self._execute(
            "UPDATE highlights SET note = ?, updated_at = ?, synced = 0 WHERE id = ?",
            (note, updated_at, highlight_id),
        )

    def delete_highlight(self, highlight_id: str) -> None:
        self._execute("DELETE FROM highlights WHERE id = ?", (highlight_id,))

    def highlights_for_book(self, book_id: str) -> List[Highlight]:
        rows = self._query(
            "SELECT * FROM highlights WHERE book_id = ? ORDER BY chapter_index, start_path",
            (book_id,),
        )
        return [self._row_to_highlight(r) for r in rows]

    def highlights_for_chapter(self, book_id: str, chapter_index: int) -> List[Highlight]:
        rows = self._query(
            "SELECT * FROM highlights WHERE book_id = ? AND chapter_index = ?",
            (book_id, chapter_index),
        )
        return [self._row_to_highlight(r) for r in rows]

    def unsynced_highlights(self) -> List[Highlight]:
        rows = self._query("SELECT * FROM highlights WHERE synced = 0")
        return [self._row_to_highlight(r) for r in rows]

    def mark_highlight_synced(self, highlight_id: str) -> None:
        self._execute("UPDATE highlights SET synced = 1 WHERE id = ?", (highlight_id,))

    @staticmethod
    def _row_to_highlight(r: sqlite3.Row) -> Highlight:
        return Highlight(
            id=r["id"], book_id=r["book_id"], chapter_index=r["chapter_index"],
            start_path=r["start_path"], start_offset=r["start_offset"],
            end_path=r["end_path"], end_offset=r["end_offset"],
            text=r["text"], color=r["color"], note=r["note"],
            created_at=r["created_at"], updated_at=r["updated_at"],
            synced=bool(r["synced"]),
        )

    # Bookmarks ----------------------------------------------------------------------

    def add_bookmark(self, b: Bookmark) -> None:
        self._execute(
            """
            INSERT OR REPLACE INTO bookmarks
            (id, book_id, chapter_index, scroll_y, anchor_path, label, created_at, synced)
            VALUES (?,?,?,?,?,?,?,?)
            """,
            (b.id, b.book_id, b.chapter_index, b.scroll_y, b.anchor_path, b.label,
             b.created_at, int(b.synced)),
        )

    def delete_bookmark(self, bookmark_id: str) -> None:
        self._execute("DELETE FROM bookmarks WHERE id = ?", (bookmark_id,))

    def bookmarks_for_book(self, book_id: str) -> List[Bookmark]:
        rows = self._query(
            "SELECT * FROM bookmarks WHERE book_id = ? ORDER BY chapter_index, scroll_y",
            (book_id,),
        )
        return [self._row_to_bookmark(r) for r in rows]

    def unsynced_bookmarks(self) -> List[Bookmark]:
        rows = self._query("SELECT * FROM bookmarks WHERE synced = 0")
        return [self._row_to_bookmark(r) for r in rows]

    def mark_bookmark_synced(self, bookmark_id: str) -> None:
        self._execute("UPDATE bookmarks SET synced = 1 WHERE id = ?", (bookmark_id,))

    @staticmethod
    def _row_to_bookmark(r: sqlite3.Row) -> Bookmark:
        return Bookmark(
            id=r["id"], book_id=r["book_id"], chapter_index=r["chapter_index"],
            scroll_y=r["scroll_y"], anchor_path=r["anchor_path"], label=r["label"],
            created_at=r["created_at"], synced=bool(r["synced"]),
        )

    # Reading sessions ----------------------------------------------------------------

    def upsert_session(self, s: ReadingSession) -> None:
        self._execute(
            """
            INSERT INTO reading_sessions
            (id, book_id, day_iso, started_at, ended_at, active_seconds, synced)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
              ended_at=excluded.ended_at,
              active_seconds=excluded.active_seconds,
              synced=excluded.synced
            """,
            (s.id, s.book_id, s.day_iso, s.started_at, s.ended_at,
             s.active_seconds, int(s.synced)),
        )

    def sessions_for_book(self, book_id: str) -> List[ReadingSession]:
        rows = self._query(
            "SELECT * FROM reading_sessions WHERE book_id = ? ORDER BY started_at",
            (book_id,),
        )
        return [self._row_to_session(r) for r in rows]

    def all_sessions(self) -> List[ReadingSession]:
        rows = self._query("SELECT * FROM reading_sessions ORDER BY started_at")
        return [self._row_to_session(r) for r in rows]

    def seconds_by_day(self) -> dict[str, float]:
        rows = self._query(
            "SELECT day_iso, SUM(active_seconds) AS total "
            "FROM reading_sessions GROUP BY day_iso"
        )
        return {r["day_iso"]: float(r["total"] or 0.0) for r in rows}

    def seconds_by_day_for_book(self, book_id: str) -> dict[str, float]:
        rows = self._query(
            "SELECT day_iso, SUM(active_seconds) AS total "
            "FROM reading_sessions WHERE book_id = ? GROUP BY day_iso",
            (book_id,),
        )
        return {r["day_iso"]: float(r["total"] or 0.0) for r in rows}

    def unsynced_sessions(self) -> List[ReadingSession]:
        rows = self._query("SELECT * FROM reading_sessions WHERE synced = 0")
        return [self._row_to_session(r) for r in rows]

    def mark_session_synced(self, session_id: str) -> None:
        self._execute(
            "UPDATE reading_sessions SET synced = 1 WHERE id = ?", (session_id,)
        )

    @staticmethod
    def _row_to_session(r: sqlite3.Row) -> ReadingSession:
        return ReadingSession(
            id=r["id"], book_id=r["book_id"], day_iso=r["day_iso"],
            started_at=r["started_at"], ended_at=r["ended_at"],
            active_seconds=r["active_seconds"], synced=bool(r["synced"]),
        )

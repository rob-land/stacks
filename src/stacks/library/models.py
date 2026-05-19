"""Data classes shared between the library, reader and sync layers."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class LocalBook:
    item_id: str
    title: str
    authors: List[str]
    series: str
    overview: str
    file_format: str
    file_path: str
    cover_path: Optional[str]
    server_url: str
    progress: float = 0.0
    downloaded: bool = False
    last_opened_at: float = 0.0
    sort_title: str = ""
    cover_url: str = ""

    @property
    def primary_author(self) -> str:
        return self.authors[0] if self.authors else ""

    @property
    def author_sort_key(self) -> str:
        return _author_sort_key(self.primary_author)

    @property
    def title_sort_key(self) -> str:
        base = self.sort_title or self.title or ""
        return _strip_leading_article(base).lower()


_LEADING_ARTICLES = ("the ", "a ", "an ")


def _strip_leading_article(text: str) -> str:
    lower = text.lower()
    for article in _LEADING_ARTICLES:
        if lower.startswith(article):
            return text[len(article):]
    return text


_SURNAME_PREFIXES = {
    "de", "del", "della", "di", "da", "du", "la", "le", "van", "von",
    "der", "den", "ten", "ter", "af", "av", "el", "al", "bin", "ibn",
    "mac", "mc", "saint", "st", "st.", "san", "santa",
}
_NAME_SUFFIXES = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv", "phd", "md"}


def _author_sort_key(author: str) -> str:
    """Return a 'Last, First' style key for ordering an author by surname.

    Handles common multi-word surnames (e.g. "Le Guin", "van der Waals") and
    strips trailing suffixes like "Jr." before picking the surname tokens.
    """
    name = (author or "").strip()
    if not name:
        return "￿"  # sort empty authors last
    if "," in name:
        return name.lower()
    parens = name.find("(")
    if parens != -1:
        name = name[:parens].strip()
    parts = name.split()
    if len(parts) <= 1:
        return name.lower()
    last_idx = len(parts) - 1
    if parts[last_idx].lower().rstrip(".,") in _NAME_SUFFIXES and last_idx > 0:
        last_idx -= 1
    # Walk backwards while preceding tokens look like surname prefixes.
    surname_start = last_idx
    while surname_start > 0:
        candidate = parts[surname_start - 1].lower().rstrip(".,")
        if candidate in _SURNAME_PREFIXES:
            surname_start -= 1
        else:
            break
    surname = " ".join(parts[surname_start:last_idx + 1])
    given = " ".join(parts[:surname_start] + parts[last_idx + 1:])
    return f"{surname}, {given}".strip(", ").lower()


@dataclass
class Highlight:
    id: str
    book_id: str
    chapter_index: int
    start_path: str
    start_offset: int
    end_path: str
    end_offset: int
    text: str
    color: str = "yellow"
    note: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    synced: bool = False

    @classmethod
    def new(cls, book_id: str, chapter_index: int, descriptor: dict, *, color: str = "yellow", note: str = "") -> "Highlight":
        return cls(
            id=str(uuid.uuid4()),
            book_id=book_id,
            chapter_index=chapter_index,
            start_path=descriptor["startPath"],
            start_offset=int(descriptor["startOffset"]),
            end_path=descriptor["endPath"],
            end_offset=int(descriptor["endOffset"]),
            text=descriptor.get("text", ""),
            color=color,
            note=note,
        )

    def descriptor(self) -> dict:
        return {
            "id": self.id,
            "startPath": self.start_path,
            "startOffset": self.start_offset,
            "endPath": self.end_path,
            "endOffset": self.end_offset,
            "color": self.color,
            "note": self.note,
        }


@dataclass
class Bookmark:
    id: str
    book_id: str
    chapter_index: int
    scroll_y: int
    anchor_path: str
    label: str = ""
    created_at: float = field(default_factory=time.time)
    synced: bool = False

    @classmethod
    def new(cls, book_id: str, chapter_index: int, scroll_y: int, anchor_path: str, label: str = "") -> "Bookmark":
        return cls(
            id=str(uuid.uuid4()),
            book_id=book_id,
            chapter_index=chapter_index,
            scroll_y=scroll_y,
            anchor_path=anchor_path,
            label=label,
        )


@dataclass
class ReadingProgress:
    book_id: str
    chapter_index: int
    chapter_percent: float
    overall_percent: float
    updated_at: float = field(default_factory=time.time)
    synced: bool = False


@dataclass
class ReadingSession:
    """One continuous span of reading for a single book.

    `active_seconds` is the wall-time the user was actually engaged with the
    reader (window focused, reader view active) — not the full
    `ended_at - started_at` gap, which would inflate counts during pauses.

    `day_iso` is the local calendar date the session *started*. Sessions that
    span midnight all count toward their start day; the alternative (splitting
    at midnight) buys negligible accuracy for the corner case it covers.
    """

    id: str
    book_id: str
    day_iso: str
    started_at: float
    ended_at: float
    active_seconds: float
    synced: bool = False

    @classmethod
    def new(cls, book_id: str, now: Optional[float] = None) -> "ReadingSession":
        ts = now if now is not None else time.time()
        return cls(
            id=str(uuid.uuid4()),
            book_id=book_id,
            day_iso=_local_day_iso(ts),
            started_at=ts,
            ended_at=ts,
            active_seconds=0.0,
        )


def _local_day_iso(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))

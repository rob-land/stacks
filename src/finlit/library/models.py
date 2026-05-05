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

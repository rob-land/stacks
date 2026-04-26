"""Coordinates annotation creation between the reader view and library."""
from __future__ import annotations

import time
from typing import Callable, Optional

from gi.repository import Adw, GLib, Gtk

from ..library.manager import LibraryManager
from ..library.models import Bookmark, Highlight


class AnnotationController:
    def __init__(self, manager: LibraryManager) -> None:
        self.manager = manager

    def create_highlight(self, book_id: str, chapter_index: int, descriptor: dict,
                         color: str = "yellow") -> Highlight:
        highlight = Highlight.new(book_id, chapter_index, descriptor, color=color)
        self.manager.add_highlight(highlight)
        return highlight

    def add_note_for_selection(self, parent: Gtk.Widget, book_id: str, chapter_index: int,
                                descriptor: dict, on_done: Callable[[Highlight], None]) -> None:
        highlight = Highlight.new(book_id, chapter_index, descriptor, color="yellow")
        dialog = Adw.AlertDialog(
            heading="Add note",
            body=f"Quote:\n\n{descriptor.get('text', '')[:240]}",
            close_response="cancel",
            default_response="save",
        )
        text_view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        text_view.set_size_request(320, 160)
        scroller = Gtk.ScrolledWindow()
        scroller.set_child(text_view)
        scroller.set_min_content_height(160)
        dialog.set_extra_child(scroller)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("save", "Save")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)

        def on_response(_d, response):
            if response == "save":
                buffer = text_view.get_buffer()
                start, end = buffer.get_bounds()
                highlight.note = buffer.get_text(start, end, False)
                highlight.updated_at = time.time()
                self.manager.add_highlight(highlight)
                on_done(highlight)

        dialog.connect("response", on_response)
        dialog.present(parent)

    def edit_note(self, parent: Gtk.Widget, highlight: Highlight,
                  on_done: Callable[[Highlight], None]) -> None:
        dialog = Adw.AlertDialog(
            heading="Edit note",
            body=highlight.text[:240],
            close_response="cancel",
            default_response="save",
        )
        text_view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        text_view.get_buffer().set_text(highlight.note or "")
        text_view.set_size_request(320, 160)
        scroller = Gtk.ScrolledWindow()
        scroller.set_child(text_view)
        scroller.set_min_content_height(160)
        dialog.set_extra_child(scroller)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.add_response("save", "Save")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)

        def on_response(_d, response):
            if response == "save":
                buffer = text_view.get_buffer()
                start, end = buffer.get_bounds()
                self.manager.update_note(highlight.id, buffer.get_text(start, end, False))
                highlight.note = buffer.get_text(start, end, False)
                on_done(highlight)
            elif response == "delete":
                self.manager.remove_highlight(highlight.id)
                on_done(highlight)

        dialog.connect("response", on_response)
        dialog.present(parent)

    def add_bookmark(self, book_id: str, chapter_index: int, scroll_y: int,
                     anchor_path: str, label: str = "") -> Bookmark:
        bookmark = Bookmark.new(book_id, chapter_index, scroll_y, anchor_path, label)
        self.manager.add_bookmark(bookmark)
        return bookmark

"""WebKit-backed reader view."""
from __future__ import annotations

import json
import logging
from typing import Optional

from gi.repository import Adw, Gdk, GLib, GObject, Gio, Gtk, WebKit

from ..annotations.controller import AnnotationController
from ..dictionary.lookup import lookup_async
from ..library.models import Bookmark, Highlight, LocalBook
from ..reader.epub import Book, Chapter, TocEntry, open_book
from ..settings import Settings
from .dictionary_popover import DictionaryPopover

log = logging.getLogger(__name__)


def _load_resource_text(path: str) -> str:
    try:
        data = Gio.resources_lookup_data(path, Gio.ResourceLookupFlags.NONE)
    except Exception:
        log.exception("Failed to load resource %s", path)
        return ""
    return data.get_data().decode("utf-8", errors="replace")


def _build_reader_html() -> str:
    # WebKitGTK does not resolve `resource://` URIs against GResource bundles
    # the way GIO would; pulling the CSS/JS in via <link>/<script> tags would
    # silently fail and leave the reader blank. Inline them at load time so
    # the shell document is fully self-contained.
    css = _load_resource_text("/land/rob/stacks/css/reader.css")
    js = _load_resource_text("/land/rob/stacks/js/reader.js")
    return (
        "<!DOCTYPE html>\n"
        "<html>\n"
        "<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1, user-scalable=no\">\n"
        "<style>\n" + css + "\n</style>\n"
        "</head>\n"
        "<body data-theme=\"light\">\n"
        "<div id=\"content\"></div>\n"
        "<script>\n" + js + "\n</script>\n"
        "</body>\n"
        "</html>\n"
    )


@Gtk.Template(resource_path="/land/rob/stacks/ui/reader.ui")
class StacksReaderView(Adw.Bin):
    __gtype_name__ = "StacksReaderView"

    __gsignals__ = {
        "back": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    reader_title: Adw.WindowTitle = Gtk.Template.Child()
    back_button: Gtk.Button = Gtk.Template.Child()
    webview_container: Gtk.Box = Gtk.Template.Child()
    selection_revealer: Gtk.Revealer = Gtk.Template.Child()
    highlight_button: Gtk.Button = Gtk.Template.Child()
    note_button: Gtk.Button = Gtk.Template.Child()
    bookmark_button: Gtk.Button = Gtk.Template.Child()
    define_button: Gtk.Button = Gtk.Template.Child()
    copy_button: Gtk.Button = Gtk.Template.Child()
    progress_scale: Gtk.Scale = Gtk.Template.Child()
    progress_adjustment: Gtk.Adjustment = Gtk.Template.Child()
    prev_button: Gtk.Button = Gtk.Template.Child()
    next_button: Gtk.Button = Gtk.Template.Child()
    toc_list: Gtk.ListBox = Gtk.Template.Child()
    bookmarks_list: Gtk.ListBox = Gtk.Template.Child()
    annotations_list: Gtk.ListBox = Gtk.Template.Child()
    toc_popover: Gtk.Popover = Gtk.Template.Child()
    reader_overlay: Gtk.Overlay = Gtk.Template.Child()

    def __init__(self, *, window) -> None:
        super().__init__()
        self.window = window
        self.settings = Settings.get_default()
        self.manager = window.library_manager
        self.annotations = AnnotationController(self.manager)

        self.book: Optional[LocalBook] = None
        self.parsed: Optional[Book] = None
        self.chapter_index: int = 0
        self.current_selection: Optional[dict] = None
        self.dictionary_popover = DictionaryPopover()
        self.dictionary_popover.set_parent(self)
        self.dictionary_popover.set_position(Gtk.PositionType.TOP)
        self.dictionary_popover.set_autohide(True)

        self._build_webview()
        self._wire_buttons()
        self._install_actions()
        self._connect_settings()
        self._suppress_progress_signal = False

    # Setup --------------------------------------------------------------------------

    def _build_webview(self) -> None:
        settings = WebKit.Settings.new()
        settings.set_javascript_can_open_windows_automatically(False)
        settings.set_enable_developer_extras(True)
        settings.set_enable_smooth_scrolling(not self.settings.e_ink_mode)
        settings.set_enable_back_forward_navigation_gestures(False)
        self._webkit_settings = settings

        ucm = WebKit.UserContentManager.new()
        ucm.register_script_message_handler("stacks", None)
        ucm.connect("script-message-received", self._on_script_message)

        # In WebKit 6 (GNOME 50 SDK) the user content manager is a
        # construct-only property, so it has to be passed at creation
        # time — there's no `set_user_content_manager()` setter.
        self.webview = WebKit.WebView(user_content_manager=ucm)
        self.webview.set_settings(settings)
        self.webview.set_hexpand(True)
        self.webview.set_vexpand(True)
        self.webview.set_background_color(Gdk.RGBA(red=0, green=0, blue=0, alpha=0))
        self.webview_container.append(self.webview)

    def _wire_buttons(self) -> None:
        self.back_button.connect("clicked", lambda *_: self.emit("back"))
        self.next_button.connect("clicked", lambda *_: self._page_forward())
        self.prev_button.connect("clicked", lambda *_: self._page_backward())
        self.progress_adjustment.connect("value-changed", self._on_progress_dragged)

        self.highlight_button.connect("clicked", lambda *_: self._action("highlight"))
        self.note_button.connect("clicked", lambda *_: self._action("note"))
        self.bookmark_button.connect("clicked", lambda *_: self._toggle_bookmark())
        self.define_button.connect("clicked", lambda *_: self._action("define"))
        self.copy_button.connect("clicked", lambda *_: self._action("copy"))

    def _install_actions(self) -> None:
        actions = Gio.SimpleActionGroup()
        for name, callback in [
            ("font-bigger", self._on_font_bigger),
            ("font-smaller", self._on_font_smaller),
            ("toggle-bookmark", lambda *_: self._toggle_bookmark()),
        ]:
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            actions.add_action(action)
        self.insert_action_group("reader", actions)

    def _connect_settings(self) -> None:
        for key in ("font-family", "font-size", "line-height", "page-margin"):
            self.settings.connect(key, self._push_settings_to_js)
        self.settings.connect("color-scheme", self._update_theme_in_js)
        self.settings.connect("e-ink-mode", self._apply_e_ink_mode)

    # Public ------------------------------------------------------------------------

    def load_book(self, book: LocalBook) -> None:
        log.info("load_book: %s file=%s", book.item_id, book.file_path)
        self.book = book
        self.manager.start_reading_session(book.item_id)
        self.reader_title.set_title(book.title)
        if book.authors:
            self.reader_title.set_subtitle(", ".join(book.authors))
        try:
            self.parsed = open_book(book.file_path)
        except Exception as exc:
            log.exception("Failed to open EPUB")
            self.window.show_toast(f"Could not open book: {exc}")
            return
        log.info("EPUB parsed: %d chapters, fixed_layout=%s",
                 len(self.parsed.chapters), self.parsed.fixed_layout)
        self._populate_toc()
        self._populate_bookmarks()
        self._populate_annotations()
        progress = self.manager.load_progress(book.item_id)
        start_chapter = progress.chapter_index if progress else 0
        start_chapter = max(0, min(start_chapter, len(self.parsed.chapters) - 1))
        start_pct = progress.chapter_percent if progress else 0.0
        self.webview.connect("load-changed", self._on_webview_load_changed)
        self.webview.load_html(_build_reader_html(), None)
        self._pending_chapter = start_chapter
        self._pending_scroll = 0
        self._pending_chapter_pct = start_pct

    # JS bridge -----------------------------------------------------------------------

    def _on_script_message(self, _ucm, message) -> None:
        try:
            payload = json.loads(message.to_json(0))
            # If the JS side stringified before posting, JSCValue.to_json
            # gives us a JSON-encoded string and we need a second decode.
            if isinstance(payload, str):
                payload = json.loads(payload)
        except Exception:
            log.exception("Bad bridge message")
            return
        if not isinstance(payload, dict):
            log.warning("unexpected bridge payload: %r", payload)
            return
        kind = payload.get("kind")
        data = payload.get("payload") or {}
        if kind == "ready":
            log.info("reader JS ready; loading chapter %s", self._pending_chapter)
            self._push_settings_to_js()
            self._update_theme_in_js()
            self._apply_e_ink_mode()
            self._load_chapter(
                self._pending_chapter,
                scroll_y=self._pending_scroll,
                chapter_pct=self._pending_chapter_pct,
            )
        elif kind == "chapter-loaded":
            self.chapter_index = int(data.get("index", 0))
        elif kind == "selection-changed":
            self.current_selection = data
            self.selection_revealer.set_reveal_child(True)
        elif kind == "selection-cleared":
            self.current_selection = None
            self.selection_revealer.set_reveal_child(False)
        elif kind == "define-word":
            word = (data.get("word") or "").strip()
            if word:
                self._show_definition(word)
        elif kind == "navigate":
            direction = data.get("direction")
            if direction == "next-chapter":
                self._page_next()
            elif direction == "prev-chapter":
                self._page_prev()
        elif kind == "progress":
            self._record_progress(data)
        elif kind == "annotation-action":
            descriptor = data.get("descriptor") or {}
            self.current_selection = descriptor
            self._action(data.get("action") or "")

    def _on_webview_load_changed(self, view, event):
        if event == WebKit.LoadEvent.FINISHED:
            view.disconnect_by_func(self._on_webview_load_changed)

    # Actions -----------------------------------------------------------------------

    def _action(self, kind: str) -> None:
        if not self.book:
            return
        descriptor = self.current_selection
        if kind == "copy" and descriptor and descriptor.get("text"):
            display = self.get_display() or Gdk.Display.get_default()
            clipboard = display.get_clipboard()
            clipboard.set(descriptor["text"])
            self.window.show_toast("Copied")
            return
        if kind == "define":
            text = (descriptor or {}).get("text", "").strip()
            word = text.split()[0] if text else ""
            if word:
                self._show_definition(word)
            return
        if not descriptor:
            return
        if kind == "highlight":
            highlight = self.annotations.create_highlight(self.book.item_id, self.chapter_index, descriptor)
            self._inject_highlight(highlight)
            self._populate_annotations()
            self.window.show_toast("Highlighted")
        elif kind == "note":
            self.annotations.add_note_for_selection(
                self.window, self.book.item_id, self.chapter_index, descriptor,
                on_done=lambda h: (self._inject_highlight(h), self._populate_annotations(),
                                   self.window.show_toast("Note saved")),
            )
        elif kind == "bookmark":
            self._toggle_bookmark()
        self.selection_revealer.set_reveal_child(False)
        self.current_selection = None

    def _toggle_bookmark(self) -> None:
        if not self.book:
            return
        bookmark = Bookmark.new(
            book_id=self.book.item_id,
            chapter_index=self.chapter_index,
            scroll_y=0,
            anchor_path="",
            label=f"Chapter {self.chapter_index + 1}",
        )
        self.manager.add_bookmark(bookmark)
        self._populate_bookmarks()
        self.window.show_toast("Bookmark added")

    def _inject_highlight(self, highlight: Highlight) -> None:
        descriptor_json = json.dumps(highlight.descriptor())
        self.webview.evaluate_javascript(
            f"window.stacks.addHighlight({descriptor_json});",
            -1, None, None, None, None, None,
        )

    # Chapter rendering --------------------------------------------------------------

    def _load_chapter(self, index: int, *, scroll_y: int = 0, chapter_pct: float = 0.0) -> None:
        if not self.parsed:
            return
        index = max(0, min(index, len(self.parsed.chapters) - 1))
        chapter = self.parsed.chapters[index]
        self.chapter_index = index
        highlights = [h.descriptor() for h in self.manager.highlights_for_chapter(self.book.item_id, index)]
        # Prepend any inlined per-chapter <style> blocks so the original CSS
        # carries through. The browser parses <style> tags inserted via
        # innerHTML so this works even when injected after page load.
        body_html = (chapter.head_html or "") + chapter.html
        opts = {
            "index": index,
            "count": len(self.parsed.chapters),
            "scrollY": scroll_y,
            "chapterPercent": float(chapter_pct),
            "highlights": highlights,
            "fixedLayout": bool(self.parsed.fixed_layout),
            "viewportWidth": chapter.viewport_width,
            "viewportHeight": chapter.viewport_height,
            "spineProperties": chapter.properties,
        }
        html_json = json.dumps(body_html)
        opts_json = json.dumps(opts)
        self.webview.evaluate_javascript(
            f"window.stacks.loadChapter({html_json}, {opts_json});",
            -1, None, None, None, None, None,
        )

    def _page_forward(self) -> None:
        # Page = one viewport. The JS side handles cross-chapter rollover
        # by emitting a `navigate` message at the chapter boundary, which
        # round-trips back through `_on_script_message` → `_page_next`.
        self.webview.evaluate_javascript(
            "window.stacks && window.stacks.pageNext && window.stacks.pageNext();",
            -1, None, None, None, None, None,
        )

    def _page_backward(self) -> None:
        self.webview.evaluate_javascript(
            "window.stacks && window.stacks.pagePrev && window.stacks.pagePrev();",
            -1, None, None, None, None, None,
        )

    def _page_next(self) -> None:
        if not self.parsed:
            return
        if self.chapter_index >= len(self.parsed.chapters) - 1:
            self.window.show_toast("End of book")
            return
        self._load_chapter(self.chapter_index + 1)

    def _page_prev(self) -> None:
        if self.chapter_index <= 0:
            return
        self._load_chapter(self.chapter_index - 1)

    def _on_progress_dragged(self, adjustment: Gtk.Adjustment) -> None:
        if self._suppress_progress_signal or not self.parsed:
            return
        target = int(adjustment.get_value() / 100 * (len(self.parsed.chapters) - 1))
        self._load_chapter(target)

    def _record_progress(self, data: dict) -> None:
        if not self.parsed or not self.book:
            return
        chapter_pct = float(data.get("chapterPercent", 0))
        chapter = int(data.get("chapter", self.chapter_index))
        chapter_count = max(1, int(data.get("chapterCount", len(self.parsed.chapters))))
        overall = (chapter + chapter_pct / 100.0) / chapter_count * 100.0
        self._suppress_progress_signal = True
        self.progress_adjustment.set_value(overall)
        self._suppress_progress_signal = False
        self.manager.save_progress(self.book.item_id, chapter, chapter_pct, overall)

    # Theming + settings -------------------------------------------------------------

    def _push_settings_to_js(self, *_args) -> None:
        settings = {
            "fontFamily": self.settings.font_family,
            "fontSize": self.settings.font_size,
            "lineHeight": self.settings.line_height,
            "pageMargin": self.settings.page_margin,
        }
        self.webview.evaluate_javascript(
            f"window.stacks && window.stacks.setSettings({json.dumps(settings)});",
            -1, None, None, None, None, None,
        )

    def _apply_e_ink_mode(self, *_args) -> None:
        enabled = self.settings.e_ink_mode
        # WebKit's smooth-scroll setting is sticky for the life of the
        # view, so keep it in sync when the toggle flips.
        if hasattr(self, "_webkit_settings"):
            self._webkit_settings.set_enable_smooth_scrolling(not enabled)
        # The selection toolbar reveals with a slide-up animation that
        # repaints on every frame — kill it on e-ink.
        transition = Gtk.RevealerTransitionType.NONE if enabled else Gtk.RevealerTransitionType.SLIDE_UP
        self.selection_revealer.set_transition_type(transition)
        self.webview.evaluate_javascript(
            f"window.stacks && window.stacks.setEInk && window.stacks.setEInk({'true' if enabled else 'false'});",
            -1, None, None, None, None, None,
        )

    def _update_theme_in_js(self, *_args) -> None:
        scheme = self.settings.color_scheme
        if scheme == "force-dark":
            theme = "dark"
        elif scheme == "force-light":
            theme = "light"
        else:
            style_manager = Adw.StyleManager.get_default()
            theme = "dark" if style_manager.get_dark() else "light"
        self.webview.evaluate_javascript(
            f"window.stacks && window.stacks.setTheme({json.dumps(theme)});",
            -1, None, None, None, None, None,
        )

    def _on_font_bigger(self, *_args) -> None:
        self.settings.font_size = min(48, self.settings.font_size + 1)

    def _on_font_smaller(self, *_args) -> None:
        self.settings.font_size = max(10, self.settings.font_size - 1)

    # TOC + bookmarks + annotations ---------------------------------------------------

    def _populate_toc(self) -> None:
        for child in list(self.toc_list):
            self.toc_list.remove(child)
        if not self.parsed:
            return

        def add(entries, depth=0):
            for entry in entries:
                row = Adw.ActionRow(
                    title=GLib.markup_escape_text(entry.title or ""),
                    activatable=True,
                )
                if depth:
                    row.set_margin_start(12 * depth)
                row.connect("activated", lambda *_, e=entry: self._jump_to_toc(e))
                self.toc_list.append(row)
                if entry.children:
                    add(entry.children, depth + 1)

        add(self.parsed.toc)

    def _jump_to_toc(self, entry: TocEntry) -> None:
        self.toc_popover.popdown()
        if entry.chapter_index >= 0:
            self._load_chapter(entry.chapter_index)

    def _populate_bookmarks(self) -> None:
        for child in list(self.bookmarks_list):
            self.bookmarks_list.remove(child)
        if not self.book:
            return
        for bm in self.manager.bookmarks(self.book.item_id):
            label = bm.label or f"Chapter {bm.chapter_index + 1}"
            row = Adw.ActionRow(title=GLib.markup_escape_text(label),
                                subtitle=f"Position {bm.scroll_y}", activatable=True)
            delete = Gtk.Button.new_from_icon_name("user-trash-symbolic")
            delete.add_css_class("flat")
            delete.connect("clicked", lambda _b, bm=bm: self._delete_bookmark(bm))
            row.add_suffix(delete)
            row.connect("activated", lambda *_, bm=bm: self._jump_to_bookmark(bm))
            self.bookmarks_list.append(row)

    def _jump_to_bookmark(self, bm: Bookmark) -> None:
        self.toc_popover.popdown()
        self._load_chapter(bm.chapter_index, scroll_y=bm.scroll_y)

    def _delete_bookmark(self, bm: Bookmark) -> None:
        self.manager.remove_bookmark(bm.id)
        self._populate_bookmarks()

    def _populate_annotations(self) -> None:
        for child in list(self.annotations_list):
            self.annotations_list.remove(child)
        if not self.book:
            return
        for highlight in self.manager.all_highlights(self.book.item_id):
            text_preview = highlight.text.strip().replace("\n", " ")[:80]
            subtitle = highlight.note or f"Chapter {highlight.chapter_index + 1}"
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(text_preview or "(empty)"),
                subtitle=GLib.markup_escape_text(subtitle),
                activatable=True,
            )
            edit = Gtk.Button.new_from_icon_name("document-edit-symbolic")
            edit.add_css_class("flat")
            edit.connect("clicked", lambda _b, h=highlight: self.annotations.edit_note(
                self.window, h, lambda _h: self._populate_annotations()))
            row.add_suffix(edit)
            row.connect("activated", lambda *_, h=highlight: self._jump_to_highlight(h))
            self.annotations_list.append(row)

    def _jump_to_highlight(self, highlight: Highlight) -> None:
        self.toc_popover.popdown()
        if highlight.chapter_index != self.chapter_index:
            self._load_chapter(highlight.chapter_index)
        descriptor_json = json.dumps(highlight.descriptor())
        self.webview.evaluate_javascript(
            f"window.stacks.scrollToDescriptor({descriptor_json});",
            -1, None, None, None, None, None,
        )

    # Dictionary --------------------------------------------------------------------

    def _show_definition(self, word: str) -> None:
        self.dictionary_popover.show_loading(word)
        self.dictionary_popover.popup()

        def on_done(definition, error):
            if definition is None:
                self.dictionary_popover.show_error(str(error) if error else "No definition found.")
            else:
                self.dictionary_popover.show_definition(definition)

        lookup_async(word, on_done)

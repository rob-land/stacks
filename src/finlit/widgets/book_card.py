"""Cover-art card used in the library grids.

The card is portrait-by-default to match how most book covers ship. After
the cover image is loaded we inspect its real dimensions; if the artwork
is landscape we widen the card so the picture isn't letterboxed.

Loading the actual image is deferred until ``set_cover_path`` is called,
so a freshly populated grid can render quickly while covers download in
the background.
"""
from __future__ import annotations

import logging
import os
from typing import Optional

from gi.repository import GObject, Gdk, GdkPixbuf, Gtk

log = logging.getLogger(__name__)

# All covers are drawn so the longer side is COVER_LONG_SIDE px; the shorter
# side is whatever preserves the artwork's natural aspect ratio. That way a
# tall portrait, a square, and a wide landscape all read at their real
# proportions without cropping or letterboxing.
COVER_LONG_SIDE = 220
PLACEHOLDER_W = 140  # 2:3 portrait while we don't know the real cover ratio
PLACEHOLDER_H = 210


class BookCard(Gtk.Button):
    __gtype_name__ = "FinlitBookCard"

    __gsignals__ = {
        "download-requested": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, book) -> None:
        super().__init__()
        self.book = book
        self.add_css_class("book-card")
        self.add_css_class("flat")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_halign(Gtk.Align.CENTER)
        box.set_valign(Gtk.Align.START)

        # Frame around the cover so we can stack a status badge in the corner.
        self._cover_overlay = Gtk.Overlay()
        self._cover = Gtk.Picture()
        self._cover.set_can_shrink(True)
        # CONTAIN preserves the artwork's aspect ratio; combined with sizing
        # the box to match (set in set_cover_path) the image fills the box
        # exactly with no cropping or letterboxing.
        self._cover.set_content_fit(Gtk.ContentFit.CONTAIN)
        self._cover.add_css_class("cover")
        self._cover.set_size_request(PLACEHOLDER_W, PLACEHOLDER_H)
        self._cover.set_paintable(_placeholder_paintable())
        self._cover_overlay.set_child(self._cover)

        self._badge = Gtk.Label()
        self._badge.add_css_class("book-status-badge")
        self._badge.set_halign(Gtk.Align.END)
        self._badge.set_valign(Gtk.Align.END)
        self._badge.set_margin_end(6)
        self._badge.set_margin_bottom(6)
        self._badge.set_visible(False)
        self._cover_overlay.add_overlay(self._badge)
        self._update_badge()

        if not book.downloaded:
            cloud = Gtk.Image.new_from_icon_name("folder-download-symbolic")
            cloud.add_css_class("book-cloud-icon")
            cloud.set_halign(Gtk.Align.START)
            cloud.set_valign(Gtk.Align.START)
            cloud.set_margin_start(6)
            cloud.set_margin_top(6)
            self._cover_overlay.add_overlay(cloud)

        box.append(self._cover_overlay)

        title = Gtk.Label(label=book.title, xalign=0.5, ellipsize=3, max_width_chars=18,
                          wrap=True, lines=2, justify=Gtk.Justification.CENTER)
        title.add_css_class("title")
        box.append(title)

        if book.authors:
            authors = Gtk.Label(label=", ".join(book.authors), xalign=0.5,
                                ellipsize=3, max_width_chars=20,
                                justify=Gtk.Justification.CENTER)
            authors.add_css_class("subtitle")
            box.append(authors)

        self.set_child(box)

        # Try to load whatever cover we already have.
        if book.cover_path and os.path.exists(book.cover_path):
            self.set_cover_path(book.cover_path)

    # Public ------------------------------------------------------------------

    def set_cover_path(self, path: Optional[str]) -> None:
        if not path or not os.path.exists(path):
            return
        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(path)
        except Exception:
            log.exception("Failed to load cover %s", path)
            return
        width = pixbuf.get_width()
        height = pixbuf.get_height()
        if width <= 0 or height <= 0:
            return
        # Scale so the longer side is COVER_LONG_SIDE; the shorter side
        # follows the natural aspect ratio.
        if width >= height:
            target_w = COVER_LONG_SIDE
            target_h = max(1, int(round(COVER_LONG_SIDE * height / width)))
        else:
            target_h = COVER_LONG_SIDE
            target_w = max(1, int(round(COVER_LONG_SIDE * width / height)))
        self._cover.set_size_request(target_w, target_h)
        texture = Gdk.Texture.new_for_pixbuf(pixbuf)
        self._cover.set_paintable(texture)

    def update_progress(self, progress: float, downloaded: bool) -> None:
        self.book.progress = progress
        self.book.downloaded = downloaded
        self._update_badge()

    # Internals ---------------------------------------------------------------

    def _update_badge(self) -> None:
        progress = self.book.progress or 0.0
        if progress >= 99.0:
            self._badge.set_label("✓")
            self._badge.add_css_class("done")
            self._badge.remove_css_class("pct")
            self._badge.set_visible(True)
        elif progress > 0.5:
            self._badge.set_label(f"{int(round(progress))}%")
            self._badge.add_css_class("pct")
            self._badge.remove_css_class("done")
            self._badge.set_visible(True)
        else:
            self._badge.set_visible(False)


_PLACEHOLDER_TEXTURE = None


def _placeholder_paintable():
    global _PLACEHOLDER_TEXTURE
    if _PLACEHOLDER_TEXTURE is not None:
        return _PLACEHOLDER_TEXTURE
    # Tiny neutral 2x3 portrait so the placeholder reads as 'book-shaped'.
    # The GNOME 50 runtime uses glycin to decode pixbufs and rejects PNGs with
    # bad CRCs, so this blob is regenerated with valid checksums.
    loader = GdkPixbuf.PixbufLoader.new_with_type("png")
    import base64
    png = base64.b64decode(
        b"iVBORw0KGgoAAAANSUhEUgAAAAIAAAADCAAAAACcgYFdAAAADUlEQVR4nGM4cYIBjAAVIQSxxkZbOQAAAABJRU5ErkJggg=="
    )
    loader.write(png)
    loader.close()
    pixbuf = loader.get_pixbuf()
    _PLACEHOLDER_TEXTURE = Gdk.Texture.new_for_pixbuf(pixbuf)
    return _PLACEHOLDER_TEXTURE

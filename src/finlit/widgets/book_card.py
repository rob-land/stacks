"""Cover-art card used in the library grid."""
from __future__ import annotations

import os

from gi.repository import GdkPixbuf, GObject, Gtk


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
        self.cover = Gtk.Picture()
        self.cover.set_can_shrink(True)
        self.cover.set_content_fit(Gtk.ContentFit.COVER)
        self.cover.set_size_request(140, 210)
        self.cover.add_css_class("cover")
        if book.cover_path and os.path.exists(book.cover_path):
            self.cover.set_filename(book.cover_path)
        else:
            self.cover.set_paintable(_placeholder_paintable())
        box.append(self.cover)

        title = Gtk.Label(label=book.title, xalign=0, ellipsize=3, max_width_chars=20)
        title.add_css_class("title")
        box.append(title)

        if book.authors:
            authors = Gtk.Label(label=", ".join(book.authors), xalign=0, ellipsize=3, max_width_chars=20)
            authors.add_css_class("subtitle")
            box.append(authors)

        progress = Gtk.ProgressBar()
        progress.add_css_class("progress")
        progress.set_fraction(min(1.0, max(0.0, book.progress / 100.0)))
        box.append(progress)

        if not book.downloaded:
            download_label = Gtk.Label(label="Tap to download")
            download_label.add_css_class("dim-label")
            box.append(download_label)

        self.set_child(box)


_PLACEHOLDER_BYTES = None


def _placeholder_paintable():
    global _PLACEHOLDER_BYTES
    if _PLACEHOLDER_BYTES is None:
        # Tiny in-memory grey square
        loader = GdkPixbuf.PixbufLoader.new_with_type("png")
        # 1x1 grey png
        import base64
        png = base64.b64decode(
            b"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVQYV2NgYAAAAAMAAWgmWQ0AAAAASUVORK5CYII="
        )
        loader.write(png)
        loader.close()
        _PLACEHOLDER_BYTES = loader.get_pixbuf()
    from gi.repository import Gdk
    return Gdk.Texture.new_for_pixbuf(_PLACEHOLDER_BYTES)

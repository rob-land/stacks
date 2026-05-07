"""Popover used to display dictionary lookups."""
from __future__ import annotations

from gi.repository import Gtk

from ..dictionary.lookup import Definition


class DictionaryPopover(Gtk.Popover):
    __gtype_name__ = "FinlitDictionaryPopover"

    def __init__(self) -> None:
        super().__init__()
        self.add_css_class("dictionary-popover")
        self._stack = Gtk.Stack()
        self._stack.set_size_request(300, 200)

        spinner = Gtk.Spinner()
        spinner.start()
        self._stack.add_named(spinner, "loading")

        self._content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._stack.add_named(self._content, "ready")

        self._error = Gtk.Label(wrap=True)
        self._stack.add_named(self._error, "error")

        scroller = Gtk.ScrolledWindow()
        scroller.set_min_content_height(220)
        scroller.set_max_content_height(360)
        scroller.set_max_content_width(360)
        scroller.set_propagate_natural_width(True)
        scroller.set_child(self._stack)
        self.set_child(scroller)

    def show_loading(self, word: str) -> None:
        self._stack.set_visible_child_name("loading")

    def show_definition(self, definition: Definition) -> None:
        for child in list(self._content):
            self._content.remove(child)
        title = Gtk.Label(label=definition.word, xalign=0)
        title.add_css_class("word")
        self._content.append(title)
        if definition.pronunciation:
            pron = Gtk.Label(label=definition.pronunciation, xalign=0)
            pron.add_css_class("dim-label")
            self._content.append(pron)
        for sense in definition.senses[:5]:
            if sense.part_of_speech:
                pos = Gtk.Label(label=sense.part_of_speech, xalign=0)
                pos.add_css_class("pos")
                self._content.append(pos)
            for d in sense.definitions[:4]:
                bullet = Gtk.Label(label=f"• {d}", xalign=0, wrap=True)
                self._content.append(bullet)
            for ex in sense.examples[:1]:
                ex_label = Gtk.Label(label=f"“{ex}”", xalign=0, wrap=True)
                ex_label.add_css_class("dim-label")
                self._content.append(ex_label)
        source = Gtk.LinkButton.new_with_label(definition.source_url, definition.source)
        source.set_halign(Gtk.Align.START)
        self._content.append(source)
        self._stack.set_visible_child_name("ready")

    def show_error(self, message: str) -> None:
        self._error.set_label(message)
        self._stack.set_visible_child_name("error")

"""Wraps GSettings for the rest of the app."""
from __future__ import annotations

import os
import uuid

from gi.repository import Gio, GLib

from .const import APP_ID


class Settings:
    """Thin wrapper around the application's GSettings schema."""

    _instance: Settings | None = None

    @classmethod
    def get_default(cls) -> Settings:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self) -> None:
        self.gsettings = Gio.Settings.new(APP_ID)
        if not self.device_id:
            self.device_id = str(uuid.uuid4())

    # Reading-related
    @property
    def color_scheme(self) -> str:
        return self.gsettings.get_string("color-scheme")

    @color_scheme.setter
    def color_scheme(self, value: str) -> None:
        self.gsettings.set_string("color-scheme", value)

    @property
    def font_family(self) -> str:
        return self.gsettings.get_string("font-family")

    @font_family.setter
    def font_family(self, value: str) -> None:
        self.gsettings.set_string("font-family", value)

    @property
    def font_size(self) -> int:
        return self.gsettings.get_int("font-size")

    @font_size.setter
    def font_size(self, value: int) -> None:
        self.gsettings.set_int("font-size", value)

    @property
    def line_height(self) -> float:
        return self.gsettings.get_double("line-height")

    @line_height.setter
    def line_height(self, value: float) -> None:
        self.gsettings.set_double("line-height", value)

    @property
    def page_margin(self) -> int:
        return self.gsettings.get_int("page-margin")

    @page_margin.setter
    def page_margin(self, value: int) -> None:
        self.gsettings.set_int("page-margin", value)

    @property
    def dictionary_source(self) -> str:
        return self.gsettings.get_string("dictionary-source")

    @dictionary_source.setter
    def dictionary_source(self, value: str) -> None:
        self.gsettings.set_string("dictionary-source", value)

    @property
    def e_ink_mode(self) -> bool:
        return self.gsettings.get_boolean("e-ink-mode")

    @e_ink_mode.setter
    def e_ink_mode(self, value: bool) -> None:
        self.gsettings.set_boolean("e-ink-mode", bool(value))

    @property
    def keep_screen_on(self) -> bool:
        return self.gsettings.get_boolean("keep-screen-on")

    @keep_screen_on.setter
    def keep_screen_on(self, value: bool) -> None:
        self.gsettings.set_boolean("keep-screen-on", bool(value))

    # Server / account
    @property
    def server_url(self) -> str:
        return self.gsettings.get_string("server-url")

    @server_url.setter
    def server_url(self, value: str) -> None:
        self.gsettings.set_string("server-url", value)

    @property
    def server_name(self) -> str:
        return self.gsettings.get_string("server-name")

    @server_name.setter
    def server_name(self, value: str) -> None:
        self.gsettings.set_string("server-name", value)

    @property
    def user_id(self) -> str:
        return self.gsettings.get_string("user-id")

    @user_id.setter
    def user_id(self, value: str) -> None:
        self.gsettings.set_string("user-id", value)

    @property
    def username(self) -> str:
        return self.gsettings.get_string("username")

    @username.setter
    def username(self, value: str) -> None:
        self.gsettings.set_string("username", value)

    @property
    def device_id(self) -> str:
        return self.gsettings.get_string("device-id")

    @device_id.setter
    def device_id(self, value: str) -> None:
        self.gsettings.set_string("device-id", value)

    # Window state
    def restore_window(self, window) -> None:
        width = self.gsettings.get_int("window-width")
        height = self.gsettings.get_int("window-height")
        window.set_default_size(width, height)
        if self.gsettings.get_boolean("window-maximized"):
            window.maximize()

    def remember_window(self, window) -> None:
        if not window.is_maximized():
            width, height = window.get_default_size()
            self.gsettings.set_int("window-width", width)
            self.gsettings.set_int("window-height", height)
        self.gsettings.set_boolean("window-maximized", window.is_maximized())

    def connect(self, key: str, callback) -> int:
        return self.gsettings.connect(f"changed::{key}", lambda *_: callback())


def user_data_dir() -> str:
    base = GLib.get_user_data_dir()
    path = os.path.join(base, "stacks")
    os.makedirs(path, exist_ok=True)
    return path


def user_cache_dir() -> str:
    base = GLib.get_user_cache_dir()
    path = os.path.join(base, "stacks")
    os.makedirs(path, exist_ok=True)
    return path

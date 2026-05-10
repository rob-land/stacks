"""Logging configuration."""
from __future__ import annotations

import logging
import logging.handlers
import os

from gi.repository import GLib

from .const import PROFILE


def configure_logging() -> None:
    profile = os.environ.get("STACKS_PROFILE", PROFILE)
    level = logging.DEBUG if profile == "development" else logging.INFO
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    root = logging.getLogger()
    root.setLevel(level)
    # Reset any handlers from third-party imports so we don't double-log.
    for h in list(root.handlers):
        root.removeHandler(h)

    stream = logging.StreamHandler()
    stream.setFormatter(fmt)
    root.addHandler(stream)

    # Inside Flatpak, app stdout is generally lost; mirror logs to a file
    # under the app's data dir so the user can attach stacks.log to bug
    # reports.
    try:
        log_dir = os.path.join(GLib.get_user_data_dir(), "stacks")
        os.makedirs(log_dir, exist_ok=True)
        path = os.path.join(log_dir, "stacks.log")
        file_handler = logging.handlers.RotatingFileHandler(
            path, maxBytes=512 * 1024, backupCount=2, encoding="utf-8"
        )
        file_handler.setFormatter(fmt)
        root.addHandler(file_handler)
        logging.getLogger(__name__).info("logging configured -> %s (level=%s)", path, level)
    except Exception:
        logging.getLogger(__name__).exception("file logging setup failed")

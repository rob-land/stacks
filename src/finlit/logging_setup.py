"""Logging configuration."""
from __future__ import annotations

import logging
import os


def configure_logging() -> None:
    level = logging.DEBUG if os.environ.get("FINLIT_PROFILE") == "development" else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

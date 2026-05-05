"""Application entry point."""
from __future__ import annotations

import sys

from .application import FinlitApplication
from .logging_setup import configure_logging


def main(version: str) -> int:
    configure_logging()
    app = FinlitApplication(version=version)
    return app.run(sys.argv)

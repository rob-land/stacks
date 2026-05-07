"""Application entry point."""
from __future__ import annotations

import sys

from .application import FinlitApplication
from .logging_setup import configure_logging


def main(version: str) -> int:
    import logging
    configure_logging()
    logging.getLogger("finlit").info("Finlit %s starting", version)
    app = FinlitApplication(version=version)
    return app.run(sys.argv)

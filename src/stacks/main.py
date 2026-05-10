"""Application entry point."""
from __future__ import annotations

import sys

from .application import StacksApplication
from .logging_setup import configure_logging


def main(version: str) -> int:
    import logging
    configure_logging()
    logging.getLogger("stacks").info("Stacks %s starting", version)
    app = StacksApplication(version=version)
    return app.run(sys.argv)

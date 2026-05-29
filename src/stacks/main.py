"""Application entry point."""
from __future__ import annotations

import logging
import sys

from .application import StacksApplication
from .logging_setup import configure_logging

log = logging.getLogger(__name__)


def main(version: str) -> int:
    configure_logging()
    log.info("Stacks %s starting", version)
    app = StacksApplication(version=version)
    return app.run(sys.argv)

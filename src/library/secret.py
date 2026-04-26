"""Wrapper around libsecret for storing the Jellyfin access token."""
from __future__ import annotations

import logging
from typing import Optional

log = logging.getLogger(__name__)

try:
    import gi
    gi.require_version("Secret", "1")
    from gi.repository import Secret
    _AVAILABLE = True
except (ImportError, ValueError):  # pragma: no cover
    Secret = None
    _AVAILABLE = False

SCHEMA_NAME = "io.github.robland.Finlit.JellyfinToken"


def _schema():  # pragma: no cover - depends on libsecret
    return Secret.Schema.new(
        SCHEMA_NAME,
        Secret.SchemaFlags.NONE,
        {"server": Secret.SchemaAttributeType.STRING, "user": Secret.SchemaAttributeType.STRING},
    )


def store_token(server_url: str, username: str, token: str) -> None:
    if not _AVAILABLE:
        log.warning("libsecret unavailable; token not stored")
        return
    try:
        Secret.password_store_sync(
            _schema(),
            {"server": server_url, "user": username},
            Secret.COLLECTION_DEFAULT,
            "Finlit Jellyfin token",
            token,
            None,
        )
    except Exception:
        log.exception("Failed to store secret")


def lookup_token(server_url: str, username: str) -> Optional[str]:
    if not _AVAILABLE:
        return None
    try:
        return Secret.password_lookup_sync(
            _schema(), {"server": server_url, "user": username}, None
        )
    except Exception:
        log.exception("Failed to look up secret")
        return None


def clear_token(server_url: str, username: str) -> None:
    if not _AVAILABLE:
        return
    try:
        Secret.password_clear_sync(
            _schema(), {"server": server_url, "user": username}, None
        )
    except Exception:
        log.exception("Failed to clear secret")

"""Token storage for the Jellyfin access token.

Tries libsecret first (the GNOME-native path); falls back to a 0600
JSON file under XDG_DATA_HOME when the secrets service is unavailable
or unreachable — Plasma Mobile without KWallet's org.freedesktop.secrets
bridge, some Phosh setups without gnome-keyring, etc. The token is
no more sensitive than the SQLite library cache that already lives
there, and the file fallback is the difference between "stay signed
in" working at all on those devices and the user landing back on the
discovery screen every launch.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Optional

from ..settings import user_data_dir

log = logging.getLogger(__name__)

try:
    import gi
    gi.require_version("Secret", "1")
    from gi.repository import Secret
    _LIBSECRET_AVAILABLE = True
except (ImportError, ValueError):  # pragma: no cover
    Secret = None
    _LIBSECRET_AVAILABLE = False

SCHEMA_NAME = "land.rob.stacks.JellyfinToken"


def _schema():  # pragma: no cover - depends on libsecret
    return Secret.Schema.new(
        SCHEMA_NAME,
        Secret.SchemaFlags.NONE,
        {"server": Secret.SchemaAttributeType.STRING, "user": Secret.SchemaAttributeType.STRING},
    )


# --- file fallback (used when libsecret isn't available or fails) ---

def _fallback_path() -> str:
    return os.path.join(user_data_dir(), "credentials.json")


def _fallback_key(server_url: str, username: str) -> str:
    return f"{server_url}|{username}"


def _fallback_read() -> dict:
    path = _fallback_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh) or {}
    except Exception:
        return {}


def _fallback_write(data: dict) -> None:
    path = _fallback_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


# --- public API ---

def store_token(server_url: str, username: str, token: str) -> None:
    if _LIBSECRET_AVAILABLE:
        try:
            Secret.password_store_sync(
                _schema(),
                {"server": server_url, "user": username},
                Secret.COLLECTION_DEFAULT,
                "Stacks Jellyfin token",
                token,
                None,
            )
            return
        except Exception:
            # libsecret loaded but the secrets service isn't reachable
            # (Plasma Mobile without KWallet's secrets bridge etc.).
            # Fall through to the file path.
            log.warning(
                "libsecret store failed; falling back to file storage",
                exc_info=True,
            )
    data = _fallback_read()
    data[_fallback_key(server_url, username)] = token
    try:
        _fallback_write(data)
    except OSError:
        log.exception("Failed to write fallback credentials file")


def lookup_token(server_url: str, username: str) -> Optional[str]:
    if _LIBSECRET_AVAILABLE:
        try:
            tok = Secret.password_lookup_sync(
                _schema(), {"server": server_url, "user": username}, None
            )
            if tok:
                return tok
            # libsecret responded but had no entry — fall through so we
            # also check the file in case a prior session stored there
            # while the secrets service was unavailable.
        except Exception:
            log.warning(
                "libsecret lookup failed; trying file fallback",
                exc_info=True,
            )
    return _fallback_read().get(_fallback_key(server_url, username))


def clear_token(server_url: str, username: str) -> None:
    if _LIBSECRET_AVAILABLE:
        try:
            Secret.password_clear_sync(
                _schema(), {"server": server_url, "user": username}, None
            )
        except Exception:
            log.warning("libsecret clear failed", exc_info=True)
    data = _fallback_read()
    if data.pop(_fallback_key(server_url, username), None) is not None:
        try:
            _fallback_write(data)
        except OSError:
            pass

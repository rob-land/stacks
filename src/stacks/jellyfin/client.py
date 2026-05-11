"""Minimal Jellyfin client used by Stacks.

Endpoints:
  POST /Users/AuthenticateByName              -> login
  POST /Sessions/Logout                       -> revoke token
  GET  /Items?IncludeItemTypes=Book           -> list books
  GET  /Items/{id}                            -> single item details
  GET  /Items/{id}/Download                   -> download EPUB
  GET  /Items/{id}/Images/Primary             -> cover image
  POST /Sessions/Playing                      -> playback start
  POST /Sessions/Playing/Progress             -> playback progress
  POST /Sessions/Playing/Stopped              -> playback stop
  POST /Items/{id}/UserData                   -> set user data
  POST /UserItems/{id}/Rating                 -> rating

We intentionally use synchronous `requests` and run network I/O in
background threads from the GTK side.
"""
from __future__ import annotations

import logging
import os
import socket
from dataclasses import dataclass
from typing import Callable, Iterable, Iterator, List, Optional
from urllib.parse import urljoin

import requests

from ..const import VERSION as CLIENT_VERSION

log = logging.getLogger(__name__)

CLIENT_NAME = "Stacks"

# Generous read timeout — Jellyfin libraries with many books and slow disks
# can take a long time to enumerate, especially behind a reverse proxy.
SLOW_QUERY_TIMEOUT = (10, 120)
COVER_TIMEOUT = (10, 60)


@dataclass
class JellyfinBook:
    item_id: str
    name: str
    sort_name: str
    series: str
    authors: List[str]
    overview: str
    file_format: str
    file_size: int
    tag_etag: str
    server_played_pct: float
    cover_url: Optional[str]


class JellyfinError(Exception):
    """Raised when the Jellyfin API returns an error."""


class JellyfinAuthError(JellyfinError):
    """Raised when the server rejects our token (HTTP 401)."""


def _raise_for_status(response: requests.Response) -> None:
    if response.status_code == 401:
        raise JellyfinAuthError("Jellyfin session is no longer valid")
    response.raise_for_status()


class JellyfinClient:
    def __init__(
        self,
        base_url: str,
        device_id: str,
        token: str | None = None,
        user_id: str | None = None,
        device_name: str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.device_id = device_id
        self.token = token
        self.user_id = user_id
        self.device_name = device_name or socket.gethostname() or "Stacks"
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})
        self._refresh_auth_header()

    # Auth ---------------------------------------------------------------------------

    def _auth_header(self) -> str:
        params = {
            "Client": CLIENT_NAME,
            "Device": self.device_name,
            "DeviceId": self.device_id,
            "Version": CLIENT_VERSION,
        }
        if self.token:
            params["Token"] = self.token
        return "MediaBrowser " + ", ".join(f'{k}="{v}"' for k, v in params.items())

    def _refresh_auth_header(self) -> None:
        self.session.headers["Authorization"] = self._auth_header()

    def authenticate(self, username: str, password: str) -> None:
        url = urljoin(self.base_url + "/", "Users/AuthenticateByName")
        body = {"Username": username, "Pw": password}
        response = self.session.post(url, json=body, timeout=15)
        if response.status_code != 200:
            raise JellyfinError(f"Authentication failed ({response.status_code})")
        data = response.json()
        self.token = data["AccessToken"]
        self.user_id = data["User"]["Id"]
        self._refresh_auth_header()

    # Quick Connect ------------------------------------------------------------------
    #
    # Three-step flow: ``initiate`` returns a short code; the user opens their
    # Jellyfin dashboard (or another already-signed-in client) and types it in;
    # we poll ``check_state`` until ``Authenticated`` flips true; then
    # ``authenticate_with_quick_connect`` swaps the secret for an access token.

    def quick_connect_enabled(self) -> bool:
        url = urljoin(self.base_url + "/", "QuickConnect/Enabled")
        response = self.session.get(url, timeout=10)
        if response.status_code == 404:
            return False
        _raise_for_status(response)
        try:
            return bool(response.json())
        except ValueError:
            return response.text.strip().lower() == "true"

    def quick_connect_initiate(self) -> dict:
        url = urljoin(self.base_url + "/", "QuickConnect/Initiate")
        response = self.session.post(url, timeout=15)
        if response.status_code == 401:
            raise JellyfinAuthError("Server rejected Quick Connect request")
        if response.status_code == 404 or response.status_code == 501:
            raise JellyfinError("Quick Connect is not enabled on this server")
        if response.status_code != 200:
            raise JellyfinError(
                f"Quick Connect initiation failed ({response.status_code})"
            )
        return response.json() or {}

    def quick_connect_check_state(self, secret: str) -> dict:
        url = urljoin(self.base_url + "/", "QuickConnect/Connect")
        response = self.session.get(url, params={"Secret": secret}, timeout=15)
        if response.status_code == 404:
            raise JellyfinError("Quick Connect request expired or was cancelled")
        _raise_for_status(response)
        return response.json() or {}

    def authenticate_with_quick_connect(self, secret: str) -> dict:
        """Finish the Quick Connect flow. Returns the ``User`` object from the
        server (with ``Id``, ``Name``, etc.) so callers can persist the
        signed-in username without an extra round-trip."""
        url = urljoin(self.base_url + "/", "Users/AuthenticateWithQuickConnect")
        response = self.session.post(url, json={"Secret": secret}, timeout=15)
        if response.status_code != 200:
            raise JellyfinError(
                f"Quick Connect authentication failed ({response.status_code})"
            )
        data = response.json()
        self.token = data["AccessToken"]
        user = data.get("User") or {}
        self.user_id = user.get("Id")
        self._refresh_auth_header()
        return user

    def logout(self) -> None:
        if not self.token:
            return
        try:
            url = urljoin(self.base_url + "/", "Sessions/Logout")
            self.session.post(url, timeout=10)
        finally:
            self.token = None
            self.user_id = None
            self._refresh_auth_header()

    def system_info(self) -> dict:
        url = urljoin(self.base_url + "/", "System/Info/Public")
        response = self.session.get(url, timeout=10)
        _raise_for_status(response)
        return response.json()

    # Library ------------------------------------------------------------------------

    def list_books(self) -> List[JellyfinBook]:
        return list(self.iter_books())

    def iter_books(
        self,
        *,
        page_size: int = 200,
        on_page: Optional[Callable[[List[JellyfinBook], int, int], bool]] = None,
    ) -> Iterator[JellyfinBook]:
        """Yield books from Jellyfin in pages.

        ``on_page`` is invoked after each page with ``(books, fetched, total)``.
        Return ``False`` to stop early.
        """
        if not self.user_id:
            raise JellyfinError("Not authenticated")
        url = urljoin(self.base_url + "/", f"Users/{self.user_id}/Items")
        start = 0
        total = -1
        while True:
            params = {
                "IncludeItemTypes": "Book",
                "Recursive": "true",
                # Drop heavy fields (Overview, MediaSources) from the index call —
                # MediaSources alone can dominate the response size for big libraries.
                "Fields": "SortName,UserData,People,SeriesName",
                "EnableImageTypes": "Primary",
                "SortBy": "SortName",
                "Limit": page_size,
                "StartIndex": start,
            }
            response = self.session.get(url, params=params, timeout=SLOW_QUERY_TIMEOUT)
            _raise_for_status(response)
            data = response.json() or {}
            items = data.get("Items") or []
            total = int(data.get("TotalRecordCount", len(items))) if total < 0 else total
            page = [self._parse_book(item) for item in items]
            for book in page:
                yield book
            start += len(items)
            if on_page is not None:
                cont = on_page(page, start, total)
                if cont is False:
                    return
            if not items or start >= total:
                return

    def fetch_media_source(self, item_id: str) -> dict:
        """Fetch the heavy MediaSources field on demand (only needed for download)."""
        if not self.user_id:
            raise JellyfinError("Not authenticated")
        url = urljoin(self.base_url + "/", f"Users/{self.user_id}/Items/{item_id}")
        params = {"Fields": "MediaSources"}
        response = self.session.get(url, params=params, timeout=20)
        _raise_for_status(response)
        return response.json() or {}

    def _parse_book(self, item: dict) -> JellyfinBook:
        media_sources = item.get("MediaSources") or []
        ms = media_sources[0] if media_sources else {}
        authors = []
        for person in item.get("People") or []:
            if person.get("Type") == "Author":
                authors.append(person.get("Name", ""))
        if not authors and item.get("AlbumArtist"):
            authors.append(item["AlbumArtist"])
        cover = None
        image_tags = item.get("ImageTags") or {}
        if image_tags.get("Primary"):
            cover = urljoin(
                self.base_url + "/",
                f"Items/{item['Id']}/Images/Primary?fillHeight=400&tag={image_tags['Primary']}",
            )
        played_pct = 0.0
        ud = item.get("UserData") or {}
        if "PlayedPercentage" in ud and ud["PlayedPercentage"] is not None:
            played_pct = float(ud["PlayedPercentage"])
        # Jellyfin returns 100% for "Played" books even when the percentage was
        # never reported; fall back to 100% if the item is marked played.
        if played_pct == 0.0 and ud.get("Played"):
            played_pct = 100.0
        return JellyfinBook(
            item_id=item["Id"],
            name=item.get("Name", "Untitled"),
            sort_name=item.get("SortName") or item.get("Name", ""),
            series=item.get("SeriesName", ""),
            authors=authors,
            overview=item.get("Overview", "") or "",
            file_format=(ms.get("Container") or "").lower(),
            file_size=int(ms.get("Size") or 0),
            tag_etag=ms.get("ETag") or item.get("Etag") or "",
            server_played_pct=played_pct,
            cover_url=cover,
        )

    def download_book(self, item_id: str, dest_path: str, *, chunk_size: int = 65536) -> None:
        url = urljoin(self.base_url + "/", f"Items/{item_id}/Download")
        with self.session.get(url, stream=True, timeout=60) as response:
            _raise_for_status(response)
            tmp = dest_path + ".part"
            with open(tmp, "wb") as fh:
                for chunk in response.iter_content(chunk_size=chunk_size):
                    if chunk:
                        fh.write(chunk)
            os.replace(tmp, dest_path)

    def download_cover(self, url: str, dest_path: str) -> None:
        response = self.session.get(url, timeout=COVER_TIMEOUT)
        _raise_for_status(response)
        with open(dest_path, "wb") as fh:
            fh.write(response.content)

    # Sync ---------------------------------------------------------------------------

    def report_progress(self, item_id: str, position_ticks: int, *, is_paused: bool = True) -> None:
        if not self.token:
            return
        url = urljoin(self.base_url + "/", "Sessions/Playing/Progress")
        body = {
            "ItemId": item_id,
            "PositionTicks": position_ticks,
            "IsPaused": is_paused,
            "PlayMethod": "DirectStream",
        }
        try:
            self.session.post(url, json=body, timeout=10)
        except requests.RequestException:
            log.exception("Failed to report progress")

    def update_user_data(self, item_id: str, *, played_percentage: float) -> None:
        if not self.user_id:
            return
        url = urljoin(self.base_url + "/", f"Users/{self.user_id}/Items/{item_id}/UserData")
        body = {"PlayedPercentage": played_percentage}
        try:
            self.session.post(url, json=body, timeout=10)
        except requests.RequestException:
            log.exception("Failed to update user data")

    def fetch_user_data(self, item_id: str) -> dict:
        if not self.user_id:
            return {}
        url = urljoin(self.base_url + "/", f"Users/{self.user_id}/Items/{item_id}")
        response = self.session.get(url, timeout=10)
        _raise_for_status(response)
        return response.json().get("UserData", {})

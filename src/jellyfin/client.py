"""Minimal Jellyfin client used by Finlit.

Endpoints:
  POST /Users/AuthenticateByName              -> login
  POST /Sessions/Logout                       -> revoke token
  GET  /Items?IncludeItemTypes=Book           -> list books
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
from typing import Iterable, List, Optional
from urllib.parse import urljoin

import requests

log = logging.getLogger(__name__)

CLIENT_NAME = "Finlit"
CLIENT_VERSION = os.environ.get("FINLIT_VERSION", "0.1.0")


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
        self.device_name = device_name or socket.gethostname() or "Finlit"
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
        response.raise_for_status()
        return response.json()

    # Library ------------------------------------------------------------------------

    def list_books(self) -> List[JellyfinBook]:
        if not self.user_id:
            raise JellyfinError("Not authenticated")
        url = urljoin(self.base_url + "/", f"Users/{self.user_id}/Items")
        params = {
            "IncludeItemTypes": "Book",
            "Recursive": "true",
            "Fields": "Overview,SortName,MediaSources,UserData,People",
            "SortBy": "SortName",
        }
        response = self.session.get(url, params=params, timeout=20)
        response.raise_for_status()
        items = response.json().get("Items", [])
        return [self._parse_book(item) for item in items]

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
            response.raise_for_status()
            tmp = dest_path + ".part"
            with open(tmp, "wb") as fh:
                for chunk in response.iter_content(chunk_size=chunk_size):
                    if chunk:
                        fh.write(chunk)
            os.replace(tmp, dest_path)

    def download_cover(self, url: str, dest_path: str) -> None:
        response = self.session.get(url, timeout=20)
        response.raise_for_status()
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
        response.raise_for_status()
        return response.json().get("UserData", {})

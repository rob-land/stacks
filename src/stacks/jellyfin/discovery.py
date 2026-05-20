"""Jellyfin server discovery.

Tries two strategies in parallel:

1. UDP broadcast on port 7359 — Jellyfin's documented client-discovery
   protocol. Servers reply with a JSON payload containing the address.
2. mDNS browsing of `_jellyfin._tcp.local.` (used by some servers).

Discovered servers are reported through a callable so the UI can populate
its list as results come in.
"""
from __future__ import annotations

import json
import logging
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass

log = logging.getLogger(__name__)

DISCOVERY_PORT = 7359
DISCOVERY_MESSAGE = b"who is JellyfinServer?"
DISCOVERY_TIMEOUT = 2.5


@dataclass(frozen=True)
class DiscoveredServer:
    name: str
    address: str
    server_id: str = ""

    @property
    def url(self) -> str:
        if self.address.startswith("http://") or self.address.startswith("https://"):
            return self.address.rstrip("/")
        return f"http://{self.address}"


class ServerDiscovery:
    """Run discovery probes off the GTK main thread."""

    def __init__(self, on_server: Callable[[DiscoveredServer], None]) -> None:
        self._on_server = on_server
        self._seen: set[str] = set()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._cancelled = False

    def start(self) -> None:
        # Long-running daemon (UDP listen + zeroconf browse loop) —
        # kept as a dedicated thread, not submitted to the shared
        # BackgroundRunner pool which is sized for one-shot work.
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="jellyfin-discovery", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Suppress any further `on_server` callbacks from this instance.
        The worker thread will still run to completion (it always exits
        within a few seconds via the UDP / mDNS timeouts) but its
        emit() calls become no-ops, so a stale discovery can't pollute
        the rescanned UI list."""
        self._cancelled = True

    def _emit(self, server: DiscoveredServer) -> None:
        with self._lock:
            if self._cancelled or server.url in self._seen:
                return
            self._seen.add(server.url)
        try:
            self._on_server(server)
        except Exception:
            log.exception("Discovery callback failed")

    def _run(self) -> None:
        try:
            self._broadcast()
        except Exception:
            log.exception("UDP discovery failed")
        try:
            self._mdns()
        except Exception:
            log.debug("mDNS discovery skipped", exc_info=True)

    def _broadcast(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(DISCOVERY_TIMEOUT)
        try:
            sock.sendto(DISCOVERY_MESSAGE, ("255.255.255.255", DISCOVERY_PORT))
            while True:
                try:
                    data, addr = sock.recvfrom(4096)
                except TimeoutError:
                    return
                try:
                    payload = json.loads(data.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                server = DiscoveredServer(
                    name=payload.get("Name", addr[0]),
                    address=payload.get("Address", f"http://{addr[0]}:8096"),
                    server_id=payload.get("Id", ""),
                )
                self._emit(server)
        finally:
            sock.close()

    def _mdns(self) -> None:
        try:
            from zeroconf import ServiceBrowser, Zeroconf
        except ImportError:
            log.debug("zeroconf not installed; skipping mDNS discovery")
            return

        results: list[DiscoveredServer] = []
        zc = Zeroconf()

        class _Listener:
            def add_service(self, zeroconf, service_type, name):
                info = zeroconf.get_service_info(service_type, name)
                if not info or not info.addresses:
                    return
                ip = socket.inet_ntoa(info.addresses[0])
                results.append(
                    DiscoveredServer(
                        name=info.server.rstrip(".") if info.server else name,
                        address=f"http://{ip}:{info.port or 8096}",
                    )
                )

            def remove_service(self, *_args, **_kwargs):
                pass

            def update_service(self, *_args, **_kwargs):
                pass

        listener = _Listener()
        ServiceBrowser(zc, "_jellyfin._tcp.local.", listener)
        try:
            import time
            time.sleep(2.0)
        finally:
            zc.close()

        for server in results:
            self._emit(server)

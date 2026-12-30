"""Downloads a file from an approved public HTTPS site.

Only hosts in the allowlist can be contacted, and every redirect is checked
again. If a site refuses, the app reports it. It never tries to get around it.
"""

from __future__ import annotations

import ipaddress
import socket
import ssl
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from .config import Settings
from .errors import BlockedSource, InvalidDocument, NotThere, TooLarge

USER_AGENT = "report-reader/1.0 (local research tool)"
_last_request: dict[str, float] = {}


def check_url(url: str, settings: Settings) -> str:
    """Return the host, or raise if this address must not be fetched."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.username or parts.password or parts.port not in (None, 443):
        raise BlockedSource("Only plain https:// addresses are allowed.")
    if host not in settings.host_allowlist:
        raise BlockedSource(f"{host or 'This address'} is not an approved source.")
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, 443)}
    except OSError:
        return host  # behind a proxy the name may not resolve here; the host is still allowlisted
    if any(not ipaddress.ip_address(a.split("%")[0]).is_global for a in addresses):
        raise BlockedSource(f"{host} points to a private network address.")
    return host


def download_report(url: str, target: Path, settings: Settings, fetch=None) -> None:
    """Save a filing. BSE moves older filings from one folder to another, so both are tried."""
    fetch = fetch or download
    try:
        fetch(url, target, settings)
    except TooLarge:
        raise
    except (BlockedSource, InvalidDocument):
        pairs = (("/AttachLive/", "/AttachHis/"), ("/AttachHis/", "/AttachLive/"))
        other = next((url.replace(a, b) for a, b in pairs if a in url), None)
        if other is None:
            raise
        fetch(other, target, settings)


def download(url: str, target: Path, settings: Settings, transport: httpx.BaseTransport | None = None,
             starts_with: bytes = b"%PDF-", kind: str = "PDF", pause: float | None = None) -> None:
    """Save one file. `starts_with` must appear near its beginning, so an error page is never kept."""
    pause = settings.download_pause_seconds if pause is None else pause
    limit = settings.max_pdf_mb * 1024 * 1024
    context = ssl.create_default_context()  # uses the operating system's certificates
    with httpx.Client(timeout=settings.download_timeout_seconds, follow_redirects=False,
                      transport=transport, verify=context,
                      headers={"User-Agent": USER_AGENT, "Accept": "*/*"}) as client:
        for _ in range(4):
            host = check_url(url, settings)
            wait = _last_request.get(host, 0) + pause - time.monotonic()
            if wait > 0 and transport is None:
                time.sleep(wait)
            _last_request[host] = time.monotonic()
            try:
                with client.stream("GET", url) as response:
                    if response.is_redirect:
                        url = urljoin(url, response.headers.get("location", ""))
                        continue
                    if response.status_code == 404:
                        raise NotThere(f"{host} has no file at this address.")
                    if response.status_code != 200:
                        raise BlockedSource(f"{host} answered with status {response.status_code}. The site is busy "
                                            "or refuses automatic requests. Try again later.")
                    received = 0
                    with open(target, "wb") as handle:
                        for block in response.iter_bytes():
                            if received == 0 and starts_with not in block[:1024]:
                                raise InvalidDocument(f"The address did not return a {kind}.")
                            received += len(block)
                            if received > limit:
                                raise TooLarge(
                                    f"The file is larger than the {settings.max_pdf_mb} MB limit.")
                            handle.write(block)
                    return
            except httpx.HTTPError as error:
                raise BlockedSource(f"{host} could not be reached ({type(error).__name__}).") from error
        raise BlockedSource("The address redirected too many times.")

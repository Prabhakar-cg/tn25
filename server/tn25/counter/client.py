"""HTTPS client the counter uses to talk to the Tn25 server.

After pairing, the counter trusts only the certificate authority it pinned (plan decision 3),
or the normal public authorities when the server uses a public certificate.
"""

from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

TIMEOUT_SECONDS = 15


class SyncError(Exception):
    """The server could not be reached or refused the request."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def _context(ca_pem: str) -> ssl.SSLContext:
    if ca_pem:
        try:
            context = ssl.create_default_context(cadata=ca_pem)  # only the pinned authority
        except ssl.SSLError as exc:
            raise SyncError("The server's certificate could not be read.") from exc
    else:
        context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def _request(
    url: str,
    context: ssl.SSLContext,
    data: dict[str, Any] | None = None,
    token: str = "",
) -> dict[str, Any]:
    if not url.startswith("https://"):
        raise SyncError("The server address must start with https://")
    headers = {"Accept": "application/json"}
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Device {token}"
    request = urllib.request.Request(url, data=body, headers=headers)  # noqa: S310 - https only
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS, context=context) as response:  # noqa: S310
            payload: dict[str, Any] = json.loads(response.read().decode())
            return payload
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode()).get("detail", exc.reason)
        except (ValueError, AttributeError):
            detail = exc.reason
        raise SyncError(str(detail), status=exc.code) from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        raise SyncError(f"Could not reach the server: {reason}") from exc


def join(base_url: str, path: str, params: dict[str, Any] | None = None) -> str:
    url = base_url.rstrip("/") + "/" + path.lstrip("/")
    if params:
        url += "?" + urllib.parse.urlencode(params)
    return url


def fetch_ca(base_url: str) -> dict[str, Any] | None:
    """Fetch the server's CA before trusting it. Returns None if the server uses a public CA.

    This one call cannot verify the server yet; it carries no secret, and the owner checks the
    fingerprint against the dashboard before the pairing code is sent over a verified link.
    """
    unverified = ssl._create_unverified_context()  # noqa: S323 - see docstring
    try:
        return _request(join(base_url, "api/sync/ca"), unverified)
    except SyncError as exc:
        if exc.status == 404:
            return None
        raise


class ServerClient:
    def __init__(self, base_url: str, ca_pem: str = "", token: str = "") -> None:
        self.base_url = base_url
        self.token = token
        self.context = _context(ca_pem)

    def pair(self, code: str) -> dict[str, Any]:
        return _request(join(self.base_url, "api/sync/pair"), self.context, data={"code": code})

    def pull(self, cursor: int) -> dict[str, Any]:
        url = join(self.base_url, "api/sync/pull", {"cursor": cursor})
        return _request(url, self.context, token=self.token)

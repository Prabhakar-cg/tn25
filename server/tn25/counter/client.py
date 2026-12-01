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

from django.utils.translation import gettext as _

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
            raise SyncError(_("The server's certificate could not be read.")) from exc
    else:
        context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: it could carry the device token to plain HTTP or another host."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _open(request: urllib.request.Request, context: ssl.SSLContext) -> Any:
    opener = urllib.request.build_opener(
        _NoRedirect(), urllib.request.HTTPSHandler(context=context)
    )
    return opener.open(request, timeout=TIMEOUT_SECONDS)


def _request(
    url: str,
    context: ssl.SSLContext,
    data: dict[str, Any] | None = None,
    token: str = "",
) -> dict[str, Any]:
    if not url.startswith("https://"):
        raise SyncError(_("The server address must start with https://"))
    headers = {"Accept": "application/json"}
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Device {token}"
    request = urllib.request.Request(url, data=body, headers=headers)  # noqa: S310 - https only
    try:
        with _open(request, context) as response:
            payload = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            raise SyncError(
                _("The server sent the counter somewhere else; check the server address."),
                status=exc.code,
            ) from exc
        try:
            detail = json.loads(exc.read().decode()).get("detail", exc.reason)
        except (ValueError, AttributeError):
            detail = exc.reason
        raise SyncError(str(detail), status=exc.code) from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        raise SyncError(_("Could not reach the server: %(reason)s") % {"reason": reason}) from exc
    if not isinstance(payload, dict):
        raise SyncError(_("The server sent an answer the counter does not understand."))
    return payload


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
        ca = _request(join(base_url, "api/sync/ca"), unverified)
    except SyncError as exc:
        if exc.status == 404:
            return None
        raise
    if not isinstance(ca.get("pem"), str) or "BEGIN CERTIFICATE" not in ca["pem"]:
        raise SyncError(_("The server sent an answer the counter does not understand."))
    return ca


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

    def push(self, entries: list[dict[str, Any]]) -> dict[str, Any]:
        url = join(self.base_url, "api/sync/push")
        return _request(url, self.context, data={"entries": entries}, token=self.token)

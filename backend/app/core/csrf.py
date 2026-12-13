"""Cross-site request forgery check for state-changing requests.

The session cookie is SameSite=Lax, which stops most cross-site POSTs, but not all of them: a
sibling subdomain counts as the same site, and several endpoints (list clear/complete/reopen,
recipe copy, AI suggest) take no body, so there is no JSON content type that would force a CORS
preflight either. This middleware asks the browser where a POST/PUT/PATCH/DELETE came from and
refuses it when the answer is another site.

- Sec-Fetch-Site (every current browser sends it): "same-origin" and "none" (typed by the user)
  pass; "same-site" and "cross-site" pass only from an origin listed in COOKBOOK_ALLOWED_ORIGINS.
- Without Sec-Fetch-Site, the Origin header decides: this host, SITE_URL or an allowed origin.
- With neither header the request isn't from a browser page (curl, scripts using an API key),
  so it passes: a forged browser request always carries at least one of them.
"""

from __future__ import annotations

import json
from urllib.parse import urlsplit

from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import settings

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
CSRF_DETAIL = "Cross-site request refused."


def _origin_of(url: str) -> str | None:
    parts = urlsplit(url.strip())
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


def trusted_origins() -> set[str]:
    origins = {_origin_of(o) for o in settings.allowed_origins_list}
    origins.add(_origin_of(settings.SITE_URL))
    origins.discard(None)
    return origins  # type: ignore[return-value]


def request_allowed(method: str, headers: dict[str, str]) -> bool:
    """True when a request may go on. headers: lower-case names."""
    if method.upper() in SAFE_METHODS:
        return True
    fetch_site = headers.get("sec-fetch-site", "").strip().lower()
    origin_header = headers.get("origin", "").strip()
    origin = _origin_of(origin_header) if origin_header and origin_header != "null" else None

    if fetch_site in ("same-origin", "none"):
        return True
    if fetch_site:  # same-site, cross-site or anything unexpected
        return origin is not None and origin in trusted_origins()
    if origin_header:
        if origin is None:  # "null" (sandboxed frame, file://) or garbage
            return False
        host = headers.get("host", "").strip().lower()
        return origin in trusted_origins() or (bool(host) and urlsplit(origin).netloc == host)
    return True


class CSRFMiddleware:
    """Pure ASGI, so it adds no BaseHTTPMiddleware overhead to every request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in SAFE_METHODS:
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        if request_allowed(scope["method"], headers):
            await self.app(scope, receive, send)
            return
        body = json.dumps({"detail": CSRF_DETAIL}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

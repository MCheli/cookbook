"""What search engines may index: the public cookbook on the main host, nothing else.

Indexable: `/`, `/grocery` and public recipe pages `/r/<slug>`. Everything else (the API, the
signed-in pages, /login, unknown paths) gets `X-Robots-Tag: noindex, nofollow`, and so does the
whole demo (`NoIndexMiddleware` in app/demo.py). robots.txt allows crawling on purpose, so search
engines can see the noindex and drop pages they already hold.
"""

from __future__ import annotations

import html
import re
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import settings
from app.db.session import get_db

NOINDEX = "noindex, nofollow"
_INDEXABLE = re.compile(r"^/(grocery/?|r/[a-z0-9-]{1,160}/?)?$")
_XML_DECL = '<?xml version="1.0" encoding="UTF-8"?>\n'
_SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"

router = APIRouter()


def indexable(path: str) -> bool:
    return not settings.DEMO_MODE and bool(_INDEXABLE.match(path))


def canonical_url(path: str) -> str:
    return settings.SITE_URL.rstrip("/") + (path.rstrip("/") or "/")


def head_tags(path: str) -> str:
    """Tags added to index.html for this path: a canonical link, or a robots noindex meta."""
    if indexable(path):
        return f'<link rel="canonical" href="{html.escape(canonical_url(path))}">'
    return f'<meta name="robots" content="{NOINDEX}">'


class SeoNoIndexMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        if not indexable(request.url.path):
            response.headers["X-Robots-Tag"] = NOINDEX
        return response


@router.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
async def robots_txt():
    body = "User-agent: *\nDisallow:\n"
    if not settings.DEMO_MODE:
        body += f"Sitemap: {settings.SITE_URL.rstrip('/')}/sitemap.xml\n"
    return PlainTextResponse(body)


@router.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
async def sitemap_xml(db: AsyncSession = Depends(get_db, scope="function")):
    if settings.DEMO_MODE:
        return PlainTextResponse("Not found", status_code=404)
    from app.models import Recipe
    from app.services.recipes import visible_clause

    rows = await db.execute(
        select(Recipe.slug, Recipe.updated_at).where(visible_clause(None)).order_by(Recipe.slug)
    )
    urls = [f"<url><loc>{escape(canonical_url('/'))}</loc></url>"]
    urls += [
        f"<url><loc>{escape(canonical_url(f'/r/{slug}'))}</loc>"
        f"<lastmod>{updated.date().isoformat()}</lastmod></url>"
        for slug, updated in rows
    ]
    body = f'{_XML_DECL}<urlset xmlns="{_SITEMAP_NS}">{"".join(urls)}</urlset>\n'
    return Response(body, media_type="application/xml")


@router.api_route("/llms.txt", methods=["GET", "HEAD"], include_in_schema=False)
async def llms_txt(db: AsyncSession = Depends(get_db, scope="function")):
    """The llms.txt convention: a Markdown index of the public recipes for AI tools."""
    if settings.DEMO_MODE:
        return PlainTextResponse("Not found", status_code=404)
    from app.models import Recipe
    from app.services.recipes import visible_clause

    rows = await db.execute(
        select(Recipe.slug, Recipe.title, Recipe.description)
        .where(visible_clause(None))
        .order_by(Recipe.title)
    )
    lines = ["# Cookbook", "", "> A personal cookbook: public recipes with ingredients and steps."]
    lines += ["", "## Recipes", ""]
    for slug, title, description in rows:
        name = re.sub(r"[\[\]\s]+", " ", title).strip()
        note = f": {' '.join(description.split())}" if description else ""
        lines.append(f"- [{name}]({canonical_url(f'/r/{slug}')}){note}")
    return PlainTextResponse("\n".join(lines) + "\n", media_type="text/markdown")

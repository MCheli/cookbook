"""Search engines: the public cookbook is indexable, the rest and the whole demo are not."""

from __future__ import annotations

import json

from app.config import settings
from app.seo import head_tags, indexable
from tests.conftest import client_for


def test_only_public_pages_are_indexable():
    for path in ("/", "/grocery", "/r/pasta-with-sausage-cream-sauce", "/r/chili/"):
        assert indexable(path), path
    for path in ("/login", "/settings", "/list", "/new", "/r/chili/edit", "/api/recipes", "/x"):
        assert not indexable(path), path
    settings.DEMO_MODE = True
    assert not indexable("/") and not indexable("/r/chili")


def test_head_tags_give_a_canonical_or_a_noindex():
    base = settings.SITE_URL.rstrip("/")
    assert head_tags("/r/chili/") == f'<link rel="canonical" href="{base}/r/chili">'
    assert head_tags("/") == f'<link rel="canonical" href="{base}/">'
    assert head_tags("/settings") == '<meta name="robots" content="noindex, nofollow">'


async def test_api_and_private_paths_send_noindex():
    async with client_for() as c:
        r = await c.get("/api/recipes")
        assert r.headers["X-Robots-Tag"] == "noindex, nofollow"
        r = await c.get("/api/health")
        assert r.headers["X-Robots-Tag"] == "noindex, nofollow"
        # Security headers stay as they were.
        assert "Content-Security-Policy" in r.headers


async def test_robots_txt_allows_crawling_and_names_the_sitemap():
    async with client_for() as c:
        r = await c.get("/robots.txt")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    base = settings.SITE_URL.rstrip("/")
    assert r.text == f"User-agent: *\nDisallow:\nSitemap: {base}/sitemap.xml\n"


async def test_sitemap_lists_public_recipes_with_lastmod():
    async with client_for() as c:
        r = await c.get("/sitemap.xml")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml")
    assert "/r/pasta-with-sausage-cream-sauce</loc><lastmod>" in r.text


async def test_demo_robots_has_no_sitemap_and_sitemap_is_404():
    settings.DEMO_MODE = True
    async with client_for() as c:
        r = await c.get("/robots.txt")
        assert r.text == "User-agent: *\nDisallow:\n"
        assert r.headers["X-Robots-Tag"] == "noindex, nofollow"
        assert (await c.get("/sitemap.xml")).status_code == 404
        assert (await c.get("/llms.txt")).status_code == 404


async def test_llms_txt_links_the_public_recipes():
    async with client_for() as c:
        r = await c.get("/llms.txt")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown")
    assert r.text.startswith("# Cookbook\n\n> ")
    base = settings.SITE_URL.rstrip("/")
    assert f"]({base}/r/pasta-with-sausage-cream-sauce)" in r.text


async def test_recipe_jsonld_has_the_recommended_fields():
    from app.main import _recipe_head

    head = await _recipe_head("pasta-with-sausage-cream-sauce")
    ld = json.loads(head.split('<script type="application/ld+json">')[1].split("</script>")[0])
    assert ld["@type"] == "Recipe" and ld["name"] and ld["recipeIngredient"]
    assert ld["datePublished"] and ld["recipeInstructions"][0]["@type"] == "HowToStep"

"""Cache headers: a deploy reaches the Home Screen app on its next check (frontend updateCheck.js)."""

from app.main import cache_control

HTML = "text/html; charset=utf-8"
IMMUTABLE = "public, max-age=31536000, immutable"


def test_hashed_assets_are_immutable():
    assert cache_control("/assets/index-abc123.js", 200, "text/javascript") == IMMUTABLE
    assert cache_control("/assets/missing.js", 404, "application/json") is None


def test_html_routes_and_manifest_are_revalidated():
    for path in ("/", "/list", "/r/chili", "/login", "/auth/callback"):
        assert cache_control(path, 200, HTML) == "no-cache", path
    assert cache_control("/manifest.webmanifest", 200, "application/manifest+json") == "no-cache"


def test_api_and_other_static_files_are_left_alone():
    assert cache_control("/api/recipes", 200, "application/json") is None
    assert cache_control("/api/recipes/pdf", 200, "application/pdf") is None
    assert cache_control("/icon-192.png", 200, "image/png") is None

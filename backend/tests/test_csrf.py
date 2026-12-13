"""State-changing requests a browser marks as cross-site are refused (app/core/csrf.py)."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.core.csrf import CSRF_DETAIL, request_allowed
from app.db.session import AsyncSessionLocal
from app.models import Recipe, ShoppingList, ShoppingListRecipe
from tests.conftest import client_for, make_user

PASTA = "pasta-with-sausage-cream-sauce"
EVIL = {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}
SIBLING = {"Origin": "https://other.markcheli.com", "Sec-Fetch-Site": "same-site"}


@pytest.mark.parametrize(
    "method,headers,allowed",
    [
        ("GET", EVIL, True),
        ("HEAD", EVIL, True),
        ("OPTIONS", EVIL, True),
        ("POST", {}, True),  # curl, scripts with an API key
        ("POST", {"sec-fetch-site": "same-origin", "origin": "https://test"}, True),
        ("POST", {"sec-fetch-site": "none"}, True),
        ("POST", {"sec-fetch-site": "cross-site", "origin": "https://evil.example"}, False),
        ("POST", {"sec-fetch-site": "cross-site"}, False),
        ("DELETE", {"sec-fetch-site": "same-site", "origin": "https://other.markcheli.com"}, False),
        ("PUT", {"sec-fetch-site": "same-site", "origin": "http://localhost:5173"}, True),
        ("PATCH", {"sec-fetch-site": "cross-site", "origin": "http://localhost:5173"}, True),
        ("POST", {"origin": "https://evil.example", "host": "test"}, False),
        ("POST", {"origin": "null", "host": "test"}, False),
        ("POST", {"origin": "http://test", "host": "test"}, True),
        ("POST", {"origin": "http://localhost:8000"}, True),
        ("POST", {"sec-fetch-site": "Cross-Site", "origin": "HTTP://LOCALHOST:5173"}, True),
    ],
)
def test_request_allowed(method, headers, allowed):
    assert request_allowed(method, headers) is allowed


async def _counts(user_id) -> tuple[int, int]:
    """(copies of anything the user owns, recipes on the user's lists)"""
    async with AsyncSessionLocal() as db:
        copies = await db.scalar(
            select(func.count())
            .select_from(Recipe)
            .where(Recipe.owner_id == user_id, Recipe.parent_id.is_not(None))
        )
        on_list = await db.scalar(
            select(func.count())
            .select_from(ShoppingListRecipe)
            .join(ShoppingList, ShoppingList.id == ShoppingListRecipe.list_id)
            .where(ShoppingList.user_id == user_id)
        )
    return copies, on_list


@pytest.mark.parametrize("headers", [EVIL, SIBLING, {"Origin": "null"}])
async def test_body_less_posts_are_refused_cross_site(headers):
    cook = await make_user("cook@test.local")
    async with client_for(cook) as c:
        pasta = (await c.get(f"/api/recipes/{PASTA}")).json()
        r = await c.post("/api/lists/current/recipes", json={"recipe_id": pasta["id"]})
        assert r.status_code < 300, r.text
        before = await _counts(cook.id)
        assert before == (0, 1)

        for path in (
            "/api/lists/current/clear",
            "/api/lists/current/complete",
            f"/api/recipes/{pasta['id']}/copy",
            "/api/ai/suggest-week",
        ):
            r = await c.post(path, headers=headers)
            assert r.status_code == 403 and r.json()["detail"] == CSRF_DETAIL, path
        r = await c.delete(f"/api/recipes/{pasta['id']}/save", headers=headers)
        assert r.status_code == 403

        # Nothing happened: no copy, and the list still holds the recipe.
        assert await _counts(cook.id) == before

        # The app's own pages still work.
        r = await c.post(
            f"/api/recipes/{pasta['id']}/copy",
            headers={"Origin": "http://test", "Sec-Fetch-Site": "same-origin"},
        )
        assert r.status_code == 201
        r = await c.post("/api/lists/current/clear", headers={"Sec-Fetch-Site": "same-origin"})
        assert r.status_code < 300

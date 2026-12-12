"""A request's changes are saved before it answers, and one user's order changes don't collide."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import httpx
from sqlalchemy import func, select

from app.db.session import AsyncSessionLocal
from app.main import app
from app.models import ShoppingList, ShoppingListRecipe
from tests.conftest import client_for, make_user

PASTA = "pasta-with-sausage-cream-sauce"
SHRIMP = "garlic-butter-shrimp"  # shares garlic (and more) with the pasta


def test_every_use_of_the_session_commits_before_the_response():
    """get_db is always asked for with scope="function" (see its docstring). One request must
    also use a single scope throughout, or it would get two sessions."""
    uses = [
        use
        for path in (Path(__file__).parent.parent / "app").rglob("*.py")
        for use in re.findall(r"Depends\(\s*get_db\b[^)]*\)", path.read_text())
    ]
    assert len(uses) > 40
    assert [u for u in uses if 'scope="function"' not in u] == []


async def test_changes_are_saved_by_the_time_the_response_starts():
    user = await make_user("cook@test.local")
    async with client_for(user) as c:
        pasta = (await c.get(f"/api/recipes/{PASTA}")).json()
    saved_at_response = []

    async def watching(scope, receive, send):
        async def watch(message):
            if message["type"] == "http.response.start":
                async with AsyncSessionLocal() as db:  # another connection: committed rows only
                    saved_at_response.append(
                        await db.scalar(select(func.count()).select_from(ShoppingListRecipe))
                    )
            await send(message)

        await app(scope, receive, watch)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=watching), base_url="http://test", cookies=c.cookies
    ) as w:
        r = await w.post("/api/lists/current/recipes", json={"recipe_id": pasta["id"]})
    assert r.status_code == 200
    assert saved_at_response == [1]


async def test_recipes_added_at_the_same_moment_all_land_on_one_order():
    user = await make_user("cook@test.local")
    async with client_for(user) as c:
        slugs = [PASTA, SHRIMP]
        ids = [(await c.get(f"/api/recipes/{s}")).json()["id"] for s in slugs]
        for _ in range(3):  # a brand-new order each round, then the adds all at once
            await c.post("/api/lists/current/clear")
            async with AsyncSessionLocal() as db:
                await db.execute(ShoppingList.__table__.delete())
                await db.commit()
            answers = await asyncio.gather(
                *(c.post("/api/lists/current/recipes", json={"recipe_id": i}) for i in ids)
            )
            assert [a.status_code for a in answers] == [200] * len(ids)
            lst = (await c.get("/api/lists/current")).json()
            assert {r["slug"] for r in lst["recipes"]} == set(slugs)
            assert sorted(r["servings_factor"] for r in lst["recipes"]) == [1.0] * len(ids)
            garlic = next(i for a in lst["aisles"] for i in a["items"] if i["key"] == "garlic")
            assert len(garlic["recipe_titles"]) >= 2
            async with AsyncSessionLocal() as db:
                assert await db.scalar(select(func.count()).select_from(ShoppingList)) == 1

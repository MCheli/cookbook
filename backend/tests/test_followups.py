"""Dec 5 review follow-ups: list privacy (#245) and request/PDF/import hardening (#244)."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from app.ai import meta as ai_meta
from app.ai.tools import run_tool
from app.core.rate_limit import WorkLimiter, pdf_limiter
from app.db.session import AsyncSessionLocal
from app.models import Recipe, User
from app.services import lists as lists_svc
from app.services import web_import
from app.services.pdf import recipe_html
from tests.conftest import client_for, get_user, make_user

SECRET = {
    "title": "Secret Saffron Stew",
    "method": "stovetop-oven",
    "servings_text": "4",
    "visibility": "public",
    "ingredients": [{"group": "Pantry", "item": "Saffron threads", "amount": "1 pinch"}],
    "steps": ["**Simmer** – Simmer it."],
    "grocery": ["**Pantry**: saffron"],
}


# --- #245: recipes the list owner can no longer view drop out of their lists ------------------


async def _owner_recipe(c) -> dict:
    r = await c.post("/api/recipes", json=SECRET)
    assert r.status_code == 201
    return r.json()


async def test_a_recipe_made_private_drops_out_of_someone_elses_list():
    owner = await get_user("owner@test.local")
    cook = await make_user("cook@test.local")
    async with client_for(owner) as o:
        secret = await _owner_recipe(o)
    async with client_for(cook) as c:
        pasta = (await c.get("/api/recipes/pasta-with-sausage-cream-sauce")).json()
        for rid in (secret["id"], pasta["id"]):
            assert (
                await c.post("/api/lists/current/recipes", json={"recipe_id": rid})
            ).status_code == 200
        before = (await c.get("/api/lists/current")).json()
        assert "Saffron" in str(before) and SECRET["title"] in str(before)

    async with client_for(owner) as o:
        assert (
            await o.put(f"/api/recipes/{secret['id']}", json={**SECRET, "visibility": "private"})
        ).status_code == 200

    async with client_for(cook) as c:
        # Read-only views leave it out, title and its ingredient lines included.
        for path in ("/api/lists/current", "/api/lists/current/cart"):
            body = (await c.get(path)).text
            assert SECRET["title"] not in body and "Saffron" not in body, path
        lst = (await c.get("/api/lists/current")).json()
        assert [r["slug"] for r in lst["recipes"]] == [pasta["slug"]]
        assert lst["counts"]["total"] == sum(len(a["items"]) for a in lst["aisles"])
        # The next rebuild drops its lines for good.
        r = await c.patch(f"/api/lists/current/recipes/{pasta['id']}", json={"servings_factor": 2})
        assert SECRET["title"] not in r.text and "Saffron" not in r.text
    async with AsyncSessionLocal() as db:
        user = await db.get(User, cook.id)
        stored = await lists_svc.current_list(db, user)
        assert not any("saffron" in i.key for i in stored.items)


async def test_a_deleted_recipe_drops_out_of_order_history():
    owner = await get_user("owner@test.local")
    cook = await make_user("cook@test.local")
    async with client_for(owner) as o:
        secret = await _owner_recipe(o)
    async with client_for(cook) as c:
        await c.post("/api/lists/current/recipes", json={"recipe_id": secret["id"]})
        await c.post("/api/lists/current/complete")
        history = (await c.get("/api/lists/history")).json()
        assert history[0]["recipes"] == [SECRET["title"]]
    async with client_for(owner) as o:
        assert (await o.delete(f"/api/recipes/{secret['id']}")).status_code == 204
    async with client_for(cook) as c:
        history = (await c.get("/api/lists/history")).json()
        assert history[0]["recipes"] == [] and history[0]["recipe_list"] == []
        current = (await c.get("/api/lists/current")).json()
        assert SECRET["title"] not in str(current["last_order"])


async def test_the_owners_own_private_recipes_stay_on_their_list():
    cook = await make_user("cook@test.local")
    async with client_for(cook) as c:
        mine = (await c.post("/api/recipes", json={**SECRET, "visibility": "private"})).json()
        await c.post("/api/lists/current/recipes", json={"recipe_id": mine["id"]})
        lst = (await c.get("/api/lists/current")).json()
        assert [r["title"] for r in lst["recipes"]] == [SECRET["title"]]
        assert "Saffron" in str(lst["aisles"])


# --- #244 (1): length caps and the PDF budget -------------------------------------------------


async def test_step_and_grocery_lines_are_capped():
    cook = await make_user("cook@test.local")
    async with client_for(cook) as c:
        ok = {**SECRET, "steps": ["x" * 2000], "grocery": ["y" * 240]}
        assert (await c.post("/api/recipes", json=ok)).status_code == 201
        for bad in ({"steps": ["x" * 2001]}, {"grocery": ["y" * 241]}):
            assert (await c.post("/api/recipes", json={**SECRET, **bad})).status_code == 422


async def test_pdf_renders_are_budgeted_but_repeats_come_from_the_cache(monkeypatch):
    monkeypatch.setattr(pdf_limiter, "budget", 2)
    async with client_for() as c:
        url = "/api/recipes/pasta-with-sausage-cream-sauce/pdf"
        assert (await c.get(url)).status_code == 200
        assert (await c.get(url + "?factor=2")).status_code == 200
        r = await c.get(url + "?factor=3")
        assert r.status_code == 429 and r.headers["retry-after"] == "60"
        # The same PDF again is served from the cache, budget or not.
        again = await c.get(url + "?factor=2")
        assert again.status_code == 200 and again.content[:4] == b"%PDF"
        # A multi-recipe PDF costs one unit per recipe.
        pdf_limiter.reset()
        both = "/api/recipes/pdf?slugs=pasta-with-sausage-cream-sauce,garlic-butter-shrimp"
        assert (await c.get(both + "&factor=1.5")).status_code == 200
        assert (await c.get(url + "?factor=4")).status_code == 429


def test_work_limiter_window():
    lim = WorkLimiter(budget=3, window_seconds=60)
    assert lim.take("a", 2) and not lim.take("a", 2) and lim.take("a", 1)
    assert not lim.take("a") and lim.take("b", 3)
    lim.window_seconds = 0
    assert lim.take("a", 3)


# --- #244 (2): recipe text can't put markup on the PDF page ----------------------------------


def test_pdf_html_escapes_inline_html_from_recipes():
    page = recipe_html(
        "## Tacos & More\n\n<img src='https://evil.test/x.png'> <b>bold</b>\n\n"
        "1. **Brown** – Cook <script>x</script> it.",
        title="<i>Order</i>",
    )
    assert "<img" not in page and "<b>bold" not in page and "<script" not in page
    assert "<i>Order" not in page and "&lt;i&gt;Order" in page
    assert "&lt;img" in page and "<strong>Brown</strong>" in page and "Tacos &amp; More" in page


# --- #244 (3): one overall deadline on the import fetch --------------------------------------


async def test_fetch_page_has_an_overall_deadline(monkeypatch):
    async def slow(url):
        await asyncio.sleep(5)
        return "never"

    monkeypatch.setattr(web_import, "_fetch", slow)
    monkeypatch.setattr(web_import, "FETCH_DEADLINE", 0.05)
    with pytest.raises(web_import.ImportError_, match="too long"):
        await web_import.fetch_page("https://example.com/")


# --- #244 (4): model-supplied tool arguments are bounded --------------------------------------


async def test_add_list_item_caps_the_amount_and_history_limit_is_at_least_one():
    cook = await make_user("cook@test.local")
    async with AsyncSessionLocal() as db:
        user = await db.get(User, cook.id)
        result, _ = await run_tool(
            db, user, "add_list_item", {"name": "Limes", "amount": "z" * 5000}, prompt=""
        )
        assert result["ok"]
        lst = await lists_svc.current_list(db, user)
        item = next(i for i in lst.items if i.name == "Limes")
        assert len(item.amount_text) == 240
        rows, _ = await run_tool(db, user, "get_cook_history", {"limit": -5}, prompt="")
        assert rows == []
        await db.commit()


# --- #244 (5): ai_meta is set by the server, never taken from a client ------------------------


async def test_client_supplied_ai_meta_is_ignored():
    cook = await make_user("cook@test.local")
    forged = {"model": "claude-opus-5-5", "prompt": "nothing", "created_at": "2020-01-01"}
    async with client_for(cook) as c:
        r = await c.post("/api/recipes", json={**SECRET, "source": "ai", "ai_meta": forged})
        assert r.status_code == 201 and r.json()["ai_meta"] is None

        issued = ai_meta.issue("claude-sonnet-5-5", "spicy stew")
        r = await c.post(
            "/api/recipes",
            json={**SECRET, "source": "ai", "ai_meta": {**issued, "created_at": "2020-01-01"}},
        )
        meta = r.json()["ai_meta"]
        assert meta["model"] == "claude-sonnet-5-5" and meta["prompt"] == "spicy stew"
        assert meta["created_at"] != "2020-01-01" and "sig" not in meta

        tampered = {**issued, "model": "claude-opus-5-5"}
        r = await c.post("/api/recipes", json={**SECRET, "source": "ai", "ai_meta": tampered})
        assert r.json()["ai_meta"] is None
    async with AsyncSessionLocal() as db:
        metas = list(await db.scalars(select(Recipe.ai_meta).where(Recipe.owner_id == cook.id)))
        assert sum(1 for m in metas if m) == 1

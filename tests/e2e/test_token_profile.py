"""An assistant's token cannot loosen the food rules it is held to; the user, signed in, can."""

import secrets
from typing import Any

import httpx
import pytest

from tests.e2e.conftest import MintToken, sign_up

START = {"diet": "veg", "allergens": ["peanut", "sesame"], "city": "Bengaluru", "budget": 500}


async def _patch(base_url: str, token: str, body: dict[str, Any]) -> httpx.Response:
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        return await http.patch(
            "/api/v1/profile", json=body, headers={"authorization": f"Bearer {token}"}
        )


async def _profile(base_url: str, token: str) -> dict[str, Any]:
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        r = await http.get("/api/v1/profile", headers={"authorization": f"Bearer {token}"})
    return r.json()["profile"]


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"allergens": []}, "allergens"),
        ({"allergens": ["peanut"]}, "allergens"),  # sesame is not tracked, and still theirs
        ({"allergens": ["sesame", "dairy"]}, "allergens"),
        ({"diet": "nonveg"}, "diet"),
        ({"diet": "eggetarian"}, "diet"),
        ({"budget": 5000}, "budget"),
        ({"budget": None}, "budget"),
        ({"allergens": ["peanut", "sesame", "dairy"], "diet": "nonveg"}, "diet"),
    ],
)
async def test_a_token_cannot_loosen_the_food_rules(
    base_url: str, mint_token: MintToken, body: dict[str, Any], field: str
):
    token = await mint_token(**START)
    before = await _profile(base_url, token)
    r = await _patch(base_url, token, body)
    assert r.status_code == 403, r.text
    error = r.json()["error"]
    assert error["code"] == "forbidden_field" and error["details"] == {"field": field}
    assert "Settings" in error["message"]
    assert await _profile(base_url, token) == before  # nothing of a refused edit is kept


@pytest.mark.parametrize(
    "body",
    [
        {"allergens": ["groundnuts", "sesame", "milk"]},
        {"diet": "jain"},
        {"diet": "veg", "allergens": ["peanut", "sesame"], "budget": 500},  # as it is
        {"budget": 300},
    ],
)
async def test_a_token_can_make_them_stricter(
    base_url: str, mint_token: MintToken, body: dict[str, Any]
):
    token = await mint_token(**START)
    r = await _patch(base_url, token, body)
    assert r.status_code == 200, r.text


async def test_the_signed_in_user_can_loosen_them(base_url: str):
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        email = f"rules-{secrets.token_hex(6)}@example.in"
        signed = await sign_up(http, {"email": email, "password": "longenough", "name": "A"})
        assert signed.status_code == 200, signed.text
        for body in (START, {"allergens": [], "diet": "nonveg", "budget": None}):
            r = await http.patch("/api/v1/profile", json=body)
            assert r.status_code == 200, r.text
        assert r.json()["profile"]["allergens"] == [] and r.json()["profile"]["diet"] == "nonveg"

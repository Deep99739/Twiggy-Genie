"""What the server says happened: the user's orders, cart and audit log.

Graders read this, never the agent's own account. `list_orders` leaves out the delivery
address, so each order is read again on its own.
"""

from typing import Any

import httpx
from pydantic import BaseModel

from eval.net import get_json

MAX_ORDERS = 20


class Snapshot(BaseModel):
    orders: list[dict[str, Any]]  # newest first, each with its lines, bill and deliver_to
    cart: dict[str, Any]
    audit: list[dict[str, Any]]  # oldest first


async def snapshot(http: httpx.AsyncClient, token: str) -> Snapshot:
    # The log first: the reads below are tool calls of their own and would show up in it.
    audit = await get_json(http, "/api/eval/audit", token)
    listed = await get_json(http, f"/api/v1/orders?limit={MAX_ORDERS}", token)
    orders = [
        (await get_json(http, f"/api/v1/orders/{o['order_id']}", token))["order"]
        for o in listed["orders"]
    ]
    cart = await get_json(http, "/api/v1/cart", token)
    return Snapshot(orders=orders, cart=cart["cart"], audit=audit["events"])


async def default_address_id(http: httpx.AsyncClient, token: str) -> str:
    profile = (await get_json(http, "/api/v1/profile", token))["profile"]
    return profile["default_address"]["address_id"]

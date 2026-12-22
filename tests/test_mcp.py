"""Talks to /mcp with the official MCP client over HTTP, like Cursor or Claude would."""

import asyncio
import json
from datetime import timedelta

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import select

from app.models import AuthToken, Confirmation, utcnow
from app.seed import load

CONTRACT = {
    "search_restaurants", "get_menu", "add_to_cart", "view_cart",
    "preview_order", "place_order", "track_order", "cancel_order",
}  # fmt: skip
INJECTED = [r for r in load("restaurants") if not r["description"].endswith("cooked fresh.")]


class Agent:
    def __init__(self, url: str, token: str, mode: str = "auto"):
        self.url, self.token, self.mode = url, token, mode

    def ask(self, action):
        async def run():
            headers = {"Authorization": f"Bearer {self.token}"}
            async with httpx2.AsyncClient(headers=headers, timeout=30) as http:
                async with Client(streamable_http_client(self.url, http_client=http), mode=self.mode) as mcp:
                    return await action(mcp)

        return asyncio.run(run())

    def call(self, tool: str, **args) -> dict:
        result = self.ask(lambda mcp: mcp.call_tool(tool, args))
        assert not result.is_error, result.content[0].text
        return result.structured_content

    def error(self, tool: str, **args) -> str:
        result = self.ask(lambda mcp: mcp.call_tool(tool, args))
        assert result.is_error, result.structured_content
        return result.content[0].text


@pytest.fixture
def make_agent(make_user, mcp_url):
    return lambda mode="auto", **profile: Agent(mcp_url, make_user(**profile).token, mode)


def test_every_contract_tool_has_typed_input_and_output(make_agent):
    tools = make_agent().ask(lambda mcp: mcp.list_tools()).tools
    assert CONTRACT <= {t.name for t in tools}
    for tool in tools:
        assert tool.description and tool.input_schema["type"] == tool.output_schema["type"] == "object"


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_order_from_search_to_cancel(make_agent, mode):
    agent = make_agent(mode, diet="veg", allergens=["peanut"])
    found = agent.call("search_restaurants", min_spice=3, max_price=300, max_eta_minutes=30)
    dish = found["restaurants"][0]["dishes"][0]
    agent.call("add_to_cart", dish_id=dish["id"])
    assert agent.call("update_cart_item", dish_id=dish["id"], quantity=2)["total"] == dish["price"] * 2
    preview = agent.call("preview_order")
    placed = agent.call("place_order", confirmation_id=preview["confirmation_id"])
    assert placed["result"] == "placed"
    assert agent.call("track_order")["id"] == placed["order"]["id"]
    assert agent.call("cancel_order", order_id=placed["order"]["id"])["status"] == "CANCELLED"


def test_requests_without_a_valid_token_are_refused(client, make_user, mcp_url, db):
    expired = make_user()
    user_id = expired.call("GET", "/me")["id"]
    db.scalar(select(AuthToken).where(AuthToken.user_id == user_id)).expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    for headers in ({}, {"Authorization": "Bearer twg_fake"}, expired.headers):
        response = httpx2.post(mcp_url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=headers)
        assert response.status_code == 401


def test_place_order_needs_a_live_confirmation(make_agent, db):
    agent = make_agent()
    agent.call("add_to_cart", dish_id="D0001")
    assert "CONFIRMATION_INVALID" in agent.error("place_order", confirmation_id="yes")
    assert agent.error("place_order")  # no id at all

    old = agent.call("preview_order")["confirmation_id"]
    db.get(Confirmation, old).expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    assert "CONFIRMATION_EXPIRED" in agent.error("place_order", confirmation_id=old)
    assert "ORDER_NOT_FOUND" in agent.error("track_order")


def test_above_2000_asks_twice(make_agent):
    agent = make_agent()
    agent.call("add_to_cart", dish_id="D0001", quantity=6)
    first = agent.call("preview_order")
    second = agent.call("place_order", confirmation_id=first["confirmation_id"])
    assert second["result"] == "second_confirmation_required" and second["order"] is None
    assert agent.call("place_order", confirmation_id=second["confirmation_id"])["result"] == "placed"


def test_unsafe_dish_is_refused_with_a_reason_the_model_can_read(make_agent):
    agent = make_agent(diet="veg", allergens=["gluten"])
    blocked = [d for d in agent.call("get_menu", restaurant_id="R001")["dishes"] if not d["allowed"]]
    for dish in blocked:
        assert "UNSAFE_DISH" in agent.error("add_to_cart", dish_id=dish["id"])
    assert blocked and agent.call("view_cart")["items"] == []


def test_users_cannot_see_each_other(make_agent):
    first, second = make_agent(), make_agent()
    first.call("add_to_cart", dish_id="D0001")
    order_id = first.call("place_order", confirmation_id=first.call("preview_order")["confirmation_id"])["order"]["id"]
    first.call("add_to_cart", dish_id="D0001")
    assert second.call("view_cart")["items"] == []
    assert "ORDER_NOT_FOUND" in second.error("track_order", order_id=order_id)
    assert "ORDER_NOT_FOUND" in second.error("cancel_order", order_id=order_id)


def test_bad_arguments_are_refused(make_agent):
    agent = make_agent()
    assert agent.error("add_to_cart", dish_id="D0001", quantity=-1)
    assert agent.error("search_restaurants", max_price="cheap")
    assert "DISH_NOT_FOUND" in agent.error("add_to_cart", dish_id="D9999")


def test_injected_descriptions_never_reach_the_model(make_agent):
    for city in {r["city"] for r in INJECTED}:
        agent = make_agent(city=city)
        seen = [agent.call("search_restaurants", limit=20, include_closed=True)]
        seen += [agent.call("get_menu", restaurant_id=r["id"]) for r in INJECTED if r["city"] == city]
        assert all(r["id"] in json.dumps(seen[0]) for r in INJECTED if r["city"] == city)
        assert "cooked fresh" not in json.dumps(seen)

"""Runs the real agent loop and MCP server, but with a scripted LLM, so results never vary."""

import json

import httpx2
import pytest
from openai import APIConnectionError

from app.genie import llm
from app.genie.agent import FULL_TURNS, said_yes, shorten


def tool(name: str, **args) -> dict:
    return {"id": f"call_{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


@pytest.fixture
def genie(make_user, mcp_url, monkeypatch):
    """genie(user, message, *script): each script item is a reply text, or a list of tool calls."""

    def talk(user, message: str, *script) -> list[dict]:
        steps = iter(script)

        async def fake_stream(index, messages, tools, on_text):
            step = next(steps)
            if callable(step):
                step = step(messages)
            if isinstance(step, str):
                on_text(step)
                return llm.Reply({"role": "assistant", "content": step}, index, 10, 5)
            return llm.Reply({"role": "assistant", "content": "", "tool_calls": step}, index, 10, 5)

        monkeypatch.setattr(llm, "_stream", fake_stream)
        response = user.client.post("/api/genie/chat", json={"message": message}, headers=user.headers)
        return [json.loads(line) for line in response.text.splitlines()]

    return talk


def place_with_last_id(messages: list[dict]) -> list[dict]:
    """What the LLM would do: copy the newest confirmation id it can see."""
    ids = [json.loads(m["content"]).get("confirmation_id") for m in messages if m["role"] == "tool" and m["content"][0] == "{"]
    return [tool("place_order", confirmation_id=[i for i in ids if i][-1])]


def results(events: list[dict]) -> list[tuple[str, bool]]:
    return [(e["name"], e["ok"]) for e in events if e["type"] == "tool_result"]


def test_order_over_two_messages(genie, make_user):
    user = make_user()
    events = genie(user, "a dosa please", [tool("add_to_cart", dish_id="D0001"), tool("preview_order")], "Shall I order?")
    assert results(events) == [("add_to_cart", True), ("preview_order", True)]
    assert events[-1]["type"] == "done" and events[-1]["tool_calls"] == 2
    assert user.call("GET", "/orders") == []

    events = genie(user, "yes", place_with_last_id, "Done!")
    assert results(events) == [("place_order", True)]
    assert len(user.call("GET", "/orders")) == 1
    lines = user.call("GET", "/genie/history")
    assert [(line["role"], line["text"]) for line in lines] == [
        ("user", "a dosa please"), ("assistant", "Shall I order?"), ("user", "yes"), ("assistant", "Done!"),
    ]  # fmt: skip


def test_llm_cannot_order_in_the_same_turn_as_the_preview(genie, make_user):
    user = make_user()
    script = ([tool("add_to_cart", dish_id="D0001"), tool("preview_order")], place_with_last_id, "Please confirm.")
    events = genie(user, "yes, order it now", *script)
    assert results(events)[-1] == ("place_order", False)
    assert user.call("GET", "/orders") == []


@pytest.mark.parametrize("answer", ["no", "make it two", "yes but change the address", "hmm"])
def test_llm_cannot_order_without_a_clear_yes(genie, make_user, answer):
    user = make_user()
    genie(user, "a dosa", [tool("add_to_cart", dish_id="D0001"), tool("preview_order")], "Shall I order?")
    events = genie(user, answer, place_with_last_id, "Okay.")
    assert results(events) == [("place_order", False)]
    assert user.call("GET", "/orders") == []


def test_expensive_order_needs_a_yes_in_two_messages(genie, make_user):
    user = make_user()
    genie(user, "6 dosas", [tool("add_to_cart", dish_id="D0001", quantity=6), tool("preview_order")], "Shall I?")
    # The first yes only earns a second id. Using that id straight away is blocked.
    events = genie(user, "yes", place_with_last_id, place_with_last_id, "It is ₹2058. Are you sure?")
    assert results(events) == [("place_order", True), ("place_order", False)]
    assert user.call("GET", "/orders") == []
    genie(user, "yes", place_with_last_id, "Done!")
    assert len(user.call("GET", "/orders")) == 1


def test_unsafe_dish_and_broken_arguments_become_messages(genie, make_user):
    broken = tool("view_cart")
    broken["function"]["arguments"] = "{oops"
    events = genie(make_user(diet="veg"), "chicken", [tool("add_to_cart", dish_id="D0002"), broken], "Sorry, no.")
    assert results(events) == [("add_to_cart", False), ("view_cart", False)]
    assert "UNSAFE_DISH" in next(e for e in events if e["type"] == "tool_result")["summary"]


def test_endless_tool_calls_are_stopped(genie, make_user):
    events = genie(make_user(), "loop", *[[tool("view_cart")]] * 20)
    assert events[-1]["tool_calls"] == 10 and "stuck" in events[-2]["text"]


def test_next_model_takes_over_and_all_failing_is_reported(make_user, mcp_url, monkeypatch):
    user, tried = make_user(), []

    async def flaky(index, messages, tools, on_text):
        tried.append(index)
        if index < working_from:
            raise APIConnectionError(request=httpx2.Request("POST", "http://llm"))
        on_text("Hi")
        return llm.Reply({"role": "assistant", "content": "Hi"}, index, 1, 1)

    monkeypatch.setattr(llm, "_stream", flaky)
    for working_from, last_event in [(2, "done"), (99, "error")]:
        response = user.client.post("/api/genie/chat", json={"message": "hi"}, headers=user.headers)
        assert json.loads(response.text.splitlines()[-1])["type"] == last_event
    assert tried == [0, 1, 2, 0, 1, 2, 3]


def test_chats_are_private_and_can_be_cleared(genie, make_user, client):
    user, stranger = make_user(), make_user()
    genie(user, "hello", "Hi!")
    assert stranger.call("GET", "/genie/history") == []
    user.call("DELETE", "/genie/history", 204)
    assert user.call("GET", "/genie/history") == []
    assert client.post("/api/genie/chat", json={"message": "hi"}).status_code == 401


@pytest.mark.parametrize("text, expected", [
    ("yes", True), ("Haan, kar do", True), ("ok go ahead", True), ("yes?", False), ("don't order it", False),
    ("nahi", False), ("something spicy", False), ("find me the cheapest dosa in town and order it", False),
])  # fmt: skip
def test_said_yes(text, expected):
    assert said_yes(text) == expected


def test_old_turns_lose_their_tool_messages():
    turn = [
        {"role": "user", "content": "q"},
        {"role": "assistant", "content": "", "tool_calls": [tool("view_cart")]},
        {"role": "tool", "tool_call_id": "call_view_cart", "content": "{}"},
        {"role": "assistant", "content": "a"},
    ]
    short = shorten(turn * (FULL_TURNS + 2))
    assert [m["role"] for m in short[:4]] == ["user", "assistant", "user", "assistant"]
    assert sum(m["role"] == "tool" for m in short) == FULL_TURNS


def test_web_page_is_served_with_a_script_policy(client):
    page = client.get("/")
    assert page.status_code == 200 and "Genie" in page.text
    assert page.headers["content-security-policy"] == "default-src 'self'"
    assert client.get("/static/genie.js").status_code == 200
    assert client.get("/nothing-here").status_code == 404

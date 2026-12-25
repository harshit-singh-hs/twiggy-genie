"""Runs the real agent loop and MCP server, but with a scripted LLM, so results never vary."""

import json

import httpx2
import pytest
from openai import APIConnectionError

from app.genie import llm
from app.genie.agent import FULL_TURNS, reply_language, said_yes, shorten


def tool(name: str, **args) -> dict:
    return {"id": f"call_{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


@pytest.fixture(autouse=True)
def rested_models(monkeypatch):
    llm._resting_until.clear()
    monkeypatch.setattr(llm, "SECOND_ROUND", 0)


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


def test_llm_cannot_swap_in_another_dish_by_itself(genie, make_user):
    user = make_user(allergens=["egg"])
    search, add = tool("search_restaurants", query="Egg Fried Rice"), tool("add_to_cart", dish_id="D0001")
    events = genie(user, "egg fried rice please", [search], [add], "Not safe for you. A dosa for ₹343?")
    assert results(events) == [("search_restaurants", True), ("add_to_cart", False)]
    assert user.call("GET", "/cart")["items"] == []
    assert results(genie(user, "ok, the dosa", [add], "Added.")) == [("add_to_cart", True)]


def test_a_failed_search_for_the_llms_own_idea_blocks_nothing(genie, make_user):
    search, add = tool("search_restaurants", query="soup"), tool("add_to_cart", dish_id="D0001")
    assert results(genie(make_user(), "a light lunch", [search, add], "Added."))[-1] == ("add_to_cart", True)


def all_models_fail(messages: list[dict]):
    raise APIConnectionError(request=httpx2.Request("POST", "http://llm"))


ONE_ROUND = [all_models_fail] * len(llm.MODELS)
DOWN = ONE_ROUND * 2


def test_all_llms_get_a_second_chance(genie, make_user):
    events = genie(make_user(), "a dosa", *ONE_ROUND, "Which one?")
    assert [e["type"] for e in events] == ["text", "done"]


def test_user_is_told_what_happened_if_the_llms_fail_half_way(genie, make_user):
    user = make_user()
    assert "stopped half way" in genie(user, "a dosa", [tool("add_to_cart", dish_id="D0001")], *DOWN)[-2]["text"]
    assert "Shall I place it?" in genie(user, "go on", [tool("preview_order")], *DOWN)[-2]["text"]
    assert "Your order is placed" in genie(user, "yes", place_with_last_id, *DOWN)[-2]["text"]
    assert len(user.call("GET", "/orders")) == 1
    assert "Your order is placed" in user.call("GET", "/genie/history")[-1]["text"]


def test_a_message_that_changed_nothing_can_be_sent_again(genie, make_user):
    user = make_user()
    events = genie(user, "a dosa", [tool("search_restaurants", query="dosa")], *DOWN)
    assert events[-1]["type"] == "error" and "try again in a minute" in events[-1]["message"]
    assert user.call("GET", "/genie/history") == []


def test_tool_calls_are_translated_between_providers():
    signed = tool("view_cart") | {"extra_content": {"google": {"thought_signature": "abc"}}}
    chat = [{"role": "assistant", "content": "", "tool_calls": [signed]}]
    unsigned_chat = [{"role": "assistant", "content": "", "tool_calls": [tool("view_cart")]}]
    assert llm._for_provider(chat, llm.GROQ) == unsigned_chat
    assert llm._for_provider(chat, llm.GEMINI) == chat
    assert "extra_content" in llm._for_provider(unsigned_chat, llm.GEMINI)[0]["tool_calls"][0]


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
    # The second message skips models 0 and 1, which failed a moment ago. The last four are the second round.
    assert tried == [0, 1, 2] + [2, 3] + [0, 1, 2, 3]
    assert "try again in a minute" in response.text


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
    ("हाँ, कर दो", True), ("ठीक है।", True), ("कहाँ है", False), ("नहीं ok", False),
    ("रद्द कर दो", False), ("radd kar do", False),
])  # fmt: skip
def test_said_yes(text, expected):
    assert said_yes(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("egg fried rice please", "English"), ("dosa under ₹300", "English"), ("make it two", "English"),
    ("kuch teekha chahiye", "Hinglish"), ("Ek dosa mangwa do", "Hinglish"), ("wahi jo hamesha mangwata hoon", "Hinglish"), ("मुझे डोसा चाहिए", "the language"),
])  # fmt: skip
def test_reply_language(text, expected):
    assert reply_language(text).startswith(expected)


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

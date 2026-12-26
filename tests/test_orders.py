import json
from datetime import datetime, timedelta

import pytest

from app.db import SessionLocal
from app.models import Confirmation, Order, utcnow
from app.routes import shop
from app.seed import load
from app.services import orders, simulator

RESTAURANTS = {r["id"]: r for r in load("restaurants")}
DISHES = load("dishes")


def find_dish(**wanted) -> dict:
    """First dish in an open Bengaluru restaurant with these exact values."""
    for d in DISHES:
        r = RESTAURANTS[d["restaurant_id"]]
        if r["city"] == "Bengaluru" and r["is_open"] and all(d[k] == v for k, v in wanted.items()):
            return d
    raise LookupError(wanted)


def preview(user) -> dict:
    return user.call("POST", "/orders/preview")


def place(user, confirmation_id: str) -> dict:
    return user.call("POST", "/orders", json={"confirmation_id": confirmation_id})


def place_error(user, confirmation_id: str) -> str:
    return user.error("POST", "/orders", json={"confirmation_id": confirmation_id})


def add_error(user, dish_id: str, expect: int = 409, **extra) -> str:
    return user.error("POST", "/cart/items", expect, json={"dish_id": dish_id, **extra})


# ---- cart ----


def test_cart_add_change_remove(make_user):
    user = make_user()
    user.add("D0001")
    cart = user.add("D0001", 2)
    assert cart["items"][0]["quantity"] == 3 and cart["total"] == 343 * 3 and cart["over_budget"]
    assert user.call("PATCH", "/cart/items/D0001", json={"quantity": 1})["total"] == 343
    assert user.call("PATCH", "/cart/items/D0001", json={"quantity": 0})["items"] == []


def test_cart_belongs_to_one_user(make_user):
    first, second = make_user(), make_user()
    first.add("D0001")
    assert second.call("GET", "/cart")["items"] == []


@pytest.mark.parametrize("profile, dish", [
    ({"allergens": ["peanut"]}, {"allergens": ["peanut"]}),
    ({"allergens": ["dairy"]}, {"name": "Butter Chicken"}),
    ({"diet": "veg"}, {"veg_type": "nonveg"}),
    ({"diet": "veg"}, {"veg_type": "egg"}),
    ({"diet": "eggetarian"}, {"veg_type": "nonveg"}),
    ({"diet": "jain"}, {"veg_type": "veg", "jain_friendly": False}),
])  # fmt: skip
def test_unsafe_dishes_cannot_be_added(make_user, profile, dish):
    user = make_user(**profile)
    assert add_error(user, find_dish(**dish)["id"]) == "UNSAFE_DISH"
    assert user.call("GET", "/cart")["items"] == []


def test_closed_far_away_and_unknown(make_user):
    user = make_user()
    closed = next(d for d in DISHES if d["restaurant_id"] == "R013")
    elsewhere = next(d for d in DISHES if d["restaurant_id"] == "R002")
    assert add_error(user, closed["id"]) == "RESTAURANT_CLOSED"
    assert add_error(user, elsewhere["id"]) == "WRONG_CITY"
    assert add_error(user, "D9999", 404) == "DISH_NOT_FOUND"


def test_quantity_limits(make_user):
    user = make_user()
    for quantity in (0, -1, 51):
        user.call("POST", "/cart/items", 422, json={"dish_id": "D0001", "quantity": quantity})
    user.add("D0001", 50)
    assert add_error(user, "D0001") == "TOO_MANY"


def test_one_restaurant_per_cart(make_user):
    user = make_user()
    user.add("D0001")
    other = next(d for d in DISHES if d["restaurant_id"] == "R007")
    assert add_error(user, other["id"]) == "DIFFERENT_RESTAURANT"
    assert user.add(other["id"], replace_cart=True)["restaurant_id"] == "R007"


# ---- confirmation ----


def test_order_happy_path(make_user):
    user = make_user()
    user.add("D0001")
    shown = preview(user)
    assert not shown["needs_second_confirmation"]
    order = place(user, shown["confirmation_id"])["order"]
    assert (order["status"], order["total"]) == ("PLACED", 343)
    assert order["delivery_address"] == shown["delivery_address"]
    assert user.call("GET", "/cart")["items"] == []
    assert place_error(user, shown["confirmation_id"]) == "CONFIRMATION_USED"
    assert len(user.call("GET", "/orders")) == 1


def test_bad_confirmations_never_place_an_order(make_user, db):
    user, thief = make_user(), make_user()
    assert user.error("POST", "/orders/preview") == "CART_EMPTY"
    assert place_error(user, "conf_invented") == "CONFIRMATION_INVALID"

    user.add("D0001")
    thief.add("D0001")
    replaced = preview(user)["confirmation_id"]
    current = preview(user)["confirmation_id"]
    assert place_error(user, replaced) == "CONFIRMATION_USED"
    assert place_error(thief, current) == "CONFIRMATION_INVALID"

    db.get(Confirmation, current).expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    assert place_error(user, current) == "CONFIRMATION_EXPIRED"
    assert user.call("GET", "/orders") == thief.call("GET", "/orders") == []


def test_changes_after_the_preview_block_the_order(make_user):
    user = make_user()
    user.add("D0001")
    confirmation = preview(user)["confirmation_id"]
    user.add("D0001")
    assert place_error(user, confirmation) == "CART_CHANGED"

    confirmation = preview(user)["confirmation_id"]
    user.call("PATCH", "/me", json={"address": "221B Baker Street"})
    assert place_error(user, confirmation) == "CART_CHANGED"


def test_new_allergy_is_checked_again_at_order_time(make_user):
    user = make_user()
    user.add(find_dish(allergens=["peanut"])["id"])
    confirmation = preview(user)["confirmation_id"]
    user.call("PATCH", "/me", json={"allergens": ["peanut"]})
    assert place_error(user, confirmation) == "UNSAFE_DISH"
    assert user.error("POST", "/orders/preview") == "UNSAFE_DISH"


def test_above_2000_needs_a_second_yes(make_user):
    user = make_user()
    user.add("D0001", 6)  # 6 x 343 = 2058
    first = preview(user)
    assert first["needs_second_confirmation"]
    answer = place(user, first["confirmation_id"])
    assert answer["result"] == "second_confirmation_required" and answer["order"] is None
    assert user.call("GET", "/orders") == []
    assert place_error(user, first["confirmation_id"]) == "CONFIRMATION_USED"
    assert place(user, answer["confirmation_id"])["result"] == "placed"


def test_second_yes_does_not_carry_over_to_a_changed_cart(make_user):
    user = make_user()
    user.add("D0001", 6)
    second = place(user, preview(user)["confirmation_id"])["confirmation_id"]
    user.add("D0001", 4)
    assert place_error(user, second) == "CART_CHANGED"


# ---- after ordering ----


def order_aged(user, db, seconds: int) -> str:
    """Place an order, then pretend it happened some time ago."""
    user.add("D0001")
    order_id = place(user, preview(user)["confirmation_id"])["order"]["id"]
    db.get(Order, order_id).placed_at = utcnow() - timedelta(seconds=seconds)
    db.commit()
    return order_id


@pytest.mark.parametrize("seconds, status, cancellable", [
    (0, "PLACED", True),
    (30, "ACCEPTED", True),
    (70, "PREPARING", False),
    (130, "OUT_FOR_DELIVERY", False),
    (999, "DELIVERED", False),
])  # fmt: skip
def test_lifecycle_and_cancelling(make_user, db, seconds, status, cancellable):
    user = make_user()
    order_id = order_aged(user, db, seconds)
    order = user.call("GET", f"/orders/{order_id}")
    assert (order["status"], order["can_cancel"]) == (status, cancellable)

    if cancellable:
        cancelled = user.call("POST", f"/orders/{order_id}/cancel")
        assert cancelled["status"] == "CANCELLED"
        assert user.call("GET", f"/orders/{order_id}")["status"] == "CANCELLED"
    assert user.error("POST", f"/orders/{order_id}/cancel") == "CANNOT_CANCEL"


def test_orders_are_private(make_user, db):
    order_id = order_aged(make_user(), db, 0)
    stranger = make_user()
    assert stranger.error("GET", f"/orders/{order_id}", 404) == "ORDER_NOT_FOUND"
    assert stranger.error("POST", f"/orders/{order_id}/cancel", 404) == "ORDER_NOT_FOUND"


def live_statuses(user, order_id: str) -> list[str]:
    """Read the live stream until the server ends it."""
    response = user.client.get(f"/api/orders/{order_id}/live", headers=user.headers)
    assert response.headers["content-type"].startswith("text/event-stream")
    return [json.loads(line[5:])["status"] for line in response.text.splitlines() if line.startswith("data:")]


def test_live_stream_sends_every_status_once_and_then_ends(make_user, monkeypatch):
    monkeypatch.setattr(shop, "LIVE_CHECK_SECONDS", 0.02)
    user = make_user()
    user.add("D0001")
    order = place(user, preview(user)["confirmation_id"])["order"]
    # A fake clock, so a slow database cannot skip a status. Each status is read twice but sent once.
    placed_at = datetime.fromisoformat(order["placed_at"])
    clock = iter([placed_at + timedelta(seconds=s) for _, s in simulator.STAGES for _ in range(2)])
    monkeypatch.setattr(orders, "utcnow", lambda: next(clock))
    assert live_statuses(user, order["id"]) == [name for name, _ in simulator.STAGES]


def test_live_stream_ends_when_the_order_is_cancelled(make_user, db, monkeypatch):
    monkeypatch.setattr(shop, "LIVE_CHECK_SECONDS", 0.02)
    user = make_user()
    order_id = order_aged(user, db, 0)

    def cancel_just_before_the_next_check():
        user.call("POST", f"/orders/{order_id}/cancel")
        return SessionLocal()

    monkeypatch.setattr(shop, "SessionLocal", cancel_just_before_the_next_check)
    assert live_statuses(user, order_id) == ["PLACED", "CANCELLED"]


def test_live_stream_is_private(make_user, db):
    order_id = order_aged(make_user(), db, 0)
    assert make_user().error("GET", f"/orders/{order_id}/live", 404) == "ORDER_NOT_FOUND"

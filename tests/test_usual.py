"""'Your usual': worked out from past orders, and checked against today's rules."""

import pytest

from app.models import Restaurant
from tests.test_genie import genie, results, rested_models, tool  # noqa: F401

DOSA, OTHER = "D0001", "D0002"  # both from R001 in Bengaluru


def order(user, dish_id: str, quantity: int = 1) -> str:
    user.add(dish_id, quantity)
    confirmation = user.call("POST", "/orders/preview")["confirmation_id"]
    return user.call("POST", "/orders", json={"confirmation_id": confirmation})["order"]["id"]


@pytest.fixture
def regular(make_user):
    """Someone who orders one dish twice, and tried another once."""
    user = make_user()
    for dish_id, quantity in [(DOSA, 2), (DOSA, 2), (OTHER, 1)]:
        order(user, dish_id, quantity)
    return user


def test_most_ordered_dish_comes_first(regular):
    usual = regular.call("GET", "/usual")
    assert [(d["dish_id"], d["times_ordered"], d["usual_quantity"], d["problem"]) for d in usual["dishes"]] == [
        (DOSA, 2, 2, None), (OTHER, 1, 1, None),
    ]  # fmt: skip
    assert usual["favourite_cuisine"]


def test_new_users_and_cancelled_orders_have_no_usual(make_user):
    user = make_user()
    empty = {"dishes": [], "favourite_cuisine": None}
    assert user.call("GET", "/usual") == empty
    user.call("POST", f"/orders/{order(user, DOSA)}/cancel")
    assert user.call("GET", "/usual") == empty


def test_a_usual_that_is_no_longer_possible_says_why(regular, db):
    regular.call("PATCH", "/me", json={"diet": "jain"})
    assert "not Jain-friendly" in regular.call("GET", "/usual")["dishes"][0]["problem"]

    regular.call("PATCH", "/me", json={"diet": "nonveg"})
    restaurant = db.get(Restaurant, "R001")
    restaurant.is_open = False
    db.commit()
    try:
        assert "closed" in regular.call("GET", "/usual")["dishes"][0]["problem"]
    finally:
        restaurant.is_open = True
        db.commit()


def test_genie_knows_the_usual_from_the_start(genie, regular):  # noqa: F811
    def add_the_usual(messages: list[dict]) -> list[dict]:
        assert f'"dish_id": "{DOSA}"' in messages[0]["content"]
        return [tool("add_to_cart", dish_id=DOSA, quantity=2), tool("preview_order")]

    assert results(genie(regular, "my usual", add_the_usual, "Shall I?")) == [("add_to_cart", True), ("preview_order", True)]

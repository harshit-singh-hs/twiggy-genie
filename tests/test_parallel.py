"""AI agents often call tools in parallel. SQLite cannot show these races, so this needs Postgres."""

import os
from concurrent.futures import ThreadPoolExecutor

import pytest

pytestmark = pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="needs Postgres")


def in_parallel(action, times: int = 5) -> list:
    with ThreadPoolExecutor(times) as pool:
        return [f.result() for f in [pool.submit(action) for _ in range(times)]]


def test_parallel_adds_are_all_counted(make_user):
    user = make_user()
    in_parallel(lambda: user.add("D0001"))
    assert user.call("GET", "/cart")["items"][0]["quantity"] == 5


def test_one_confirmation_places_one_order(make_user):
    user = make_user()
    user.add("D0001")
    body = {"confirmation_id": user.call("POST", "/orders/preview")["confirmation_id"]}

    def place() -> int:
        return user.client.post("/api/orders", json=body, headers=user.headers).status_code

    assert sorted(in_parallel(place)) == [200, 409, 409, 409, 409]
    assert len(user.call("GET", "/orders")) == 1

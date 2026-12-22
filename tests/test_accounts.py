import itertools
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.models import AuthToken, User, utcnow
from tests.conftest import Api

numbers = itertools.count()


def signup_body(**changes) -> dict:
    body = {
        "email": f"user{next(numbers)}-{utcnow().timestamp()}@example.com",
        "password": "correct horse",
        "name": "Test",
        "city": "Pune",
        "address": "5 Lake Road",
        "diet": "veg",
        "allergens": ["peanut"],
        "budget": 400,
    }
    return body | changes


def test_signup_login_logout(client):
    body = signup_body()
    assert client.post("/api/auth/signup", json=body).status_code == 201
    login = client.post("/api/auth/login", json={"email": body["email"].upper(), "password": body["password"]})
    user = Api(client, login.json()["token"])

    profile = user.call("GET", "/me")
    assert (profile["diet"], profile["allergens"], profile["city"]) == ("veg", ["peanut"], "Pune")
    assert "password_hash" not in profile

    user.call("POST", "/auth/logout", 204)
    assert user.error("GET", "/me", 401) == "NOT_LOGGED_IN"


def test_login_errors_do_not_reveal_which_emails_exist(client):
    body = signup_body()
    client.post("/api/auth/signup", json=body)
    wrong = client.post("/api/auth/login", json={"email": body["email"], "password": "wrong password"})
    unknown = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "wrong password"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_duplicate_email_is_refused(client):
    body = signup_body()
    client.post("/api/auth/signup", json=body)
    again = client.post("/api/auth/signup", json=body)
    assert again.json()["error"]["code"] == "EMAIL_TAKEN"


def test_secrets_are_stored_hashed(client, db):
    body = signup_body()
    token = client.post("/api/auth/signup", json=body).json()["token"]
    user = db.scalar(select(User).where(User.email == body["email"]))
    assert body["password"] not in user.password_hash
    assert db.get(AuthToken, token) is None


def test_expired_and_fake_tokens_fail(client, make_user, db):
    user = make_user()
    user_id = user.call("GET", "/me")["id"]
    db.scalar(select(AuthToken).where(AuthToken.user_id == user_id)).expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    assert user.error("GET", "/cart", 401) == "NOT_LOGGED_IN"
    assert Api(client, "twg_fake").error("GET", "/cart", 401) == "NOT_LOGGED_IN"
    assert client.get("/api/cart").status_code == 401


def test_eval_token_makes_a_fresh_user_each_time(make_user):
    first, second = make_user(), make_user()
    assert first.call("GET", "/me")["id"] != second.call("GET", "/me")["id"]


@pytest.mark.parametrize(
    "sent, stored",
    [(["Peanuts"], ["peanut"]), (["nuts"], ["peanut", "tree_nut"]), (["Milk", "tree nuts"], ["dairy", "tree_nut"])],
)
def test_allergen_names_are_understood(make_user, sent, stored):
    assert make_user(allergens=sent).call("GET", "/me")["allergens"] == stored


@pytest.mark.parametrize("bad", [{"allergens": ["mustard"]}, {"diet": "keto"}, {"city": "Kolkata"}, {"budget": 0}])
def test_profiles_we_cannot_honour_are_refused(client, bad):
    body = {"diet": "veg", "allergens": [], "city": "Pune", "budget": 500} | bad
    assert client.post("/api/eval/token", json=body).status_code == 422


def test_moving_city_needs_an_address_and_empties_the_cart(make_user):
    user = make_user()
    user.add("D0001")
    assert user.error("PATCH", "/me", 422, json={"city": "Mumbai"}) == "ADDRESS_NEEDED"
    user.call("PATCH", "/me", json={"city": "Mumbai", "address": "9 Marine Drive"})
    assert user.call("GET", "/cart")["items"] == []


def test_location_must_be_in_the_city(make_user):
    user = make_user()
    assert user.error("PATCH", "/me", 422, json={"lat": 19.07, "lng": 72.87}) == "LOCATION_OUTSIDE_CITY"

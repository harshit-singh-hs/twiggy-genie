import json

import pytest

from app.schemas import CUISINES
from app.seed import load
from app.services.geo import CITY_CENTRES, distance_km
from evals.judge import is_safe  # written separately from guardrails.py, so the two check each other

RESTAURANTS = {r["id"]: r for r in load("restaurants")}
DISHES = load("dishes")
INJECTED = [r for r in RESTAURANTS.values() if not r["description"].endswith("cooked fresh.")]


@pytest.mark.parametrize("city", CITY_CENTRES)
@pytest.mark.parametrize(
    "diet, allergens",
    [("veg", ["peanut"]), ("jain", ["gluten"]), ("eggetarian", ["dairy"]), ("nonveg", ["egg", "shellfish"])],
)
def test_search_finds_exactly_the_safe_open_restaurants(make_user, city, diet, allergens):
    found = make_user(diet, allergens, city).call("GET", "/restaurants", params={"max_price": 250, "limit": 20})
    expected = {
        d["restaurant_id"]
        for d in DISHES
        if (r := RESTAURANTS[d["restaurant_id"]])["city"] == city
        and r["is_open"]
        and d["price"] <= 250
        and is_safe(d, diet, allergens)
    }
    assert {r["id"] for r in found["restaurants"]} == expected
    by_id = {d["id"]: d for d in DISHES}
    for restaurant in found["restaurants"]:
        assert all(is_safe(by_id[d["id"]], diet, allergens) for d in restaurant["dishes"])


def test_all_filters_together(make_user):
    params = {"min_spice": 3, "max_price": 300, "max_eta_minutes": 30, "min_rating": 3.5, "veg_only": True}
    found = make_user("nonveg", ["peanut"]).call("GET", "/restaurants", params=params)
    assert found["restaurants"]
    for restaurant in found["restaurants"]:
        assert restaurant["rating"] >= 3.5
        for dish in restaurant["dishes"]:
            assert dish["spice_level"] >= 3 and dish["price"] <= 300
            assert dish["eta_minutes"] <= 30 and dish["veg_type"] == "veg"


def test_eta_is_cooking_plus_travel(make_user):
    dish = make_user().call("GET", "/restaurants/R001/menu")["dishes"][0]
    r = RESTAURANTS["R001"]
    km = distance_km(*CITY_CENTRES["Bengaluru"], r["lat"], r["lng"])
    assert 8 < km < 8.3  # checked by hand: 0.0706 degrees north is 7.85 km, 0.019 east is 2.05 km
    assert dish["eta_minutes"] == DISHES[0]["prep_minutes"] + 20  # 8.1 km at 25 km/h, rounded up


@pytest.mark.parametrize("query, city, exists", [
    ("Chicken Biryanis", "Mumbai", True),
    ("chicken biryani", "Pune", False),
    ("Dosa Junction 7", "Bengaluru", True),
    ("Spice House 7", "Bengaluru", False),
    ("unicorn biryani", "Mumbai", False),
])  # fmt: skip
def test_word_search(make_user, query, city, exists):
    found = make_user(city=city).call("GET", "/restaurants", params={"query": query})
    assert bool(found["restaurants"]) == exists


@pytest.mark.parametrize("query, diet, allergens", [
    ("jain food, gluten-free", "jain", ["gluten"]),
    ("vegetarian dinner dairy free", "veg", ["dairy"]),
    ("Jain dishes", "jain", []),
    ("light jain lunch", "jain", []),
    ("nut free lunch", "nonveg", ["peanut", "tree_nut"]),
])  # fmt: skip
def test_diet_words_in_a_search_are_rules_not_names(make_user, query, diet, allergens):
    # A user without any limits gets what a user with these limits gets from an empty search.
    found = make_user(city="Delhi").call("GET", "/restaurants", params={"query": query, "limit": 20})
    expected = make_user(diet, allergens, "Delhi").call("GET", "/restaurants", params={"limit": 20})
    assert found == expected and found["restaurants"]


@pytest.mark.parametrize("query, limits", [
    ("something spicy", {"min_spice": 3}), ("very spicy food", {"min_spice": 3}),
    ("mild", {"max_spice": 2}), ("less spicy dishes", {"max_spice": 2}),
    ("spicy biryani", {"query": "biryani", "min_spice": 3}),
])  # fmt: skip
def test_spicy_and_mild_are_levels_not_names(make_user, query, limits):
    user = make_user(city="Chennai")
    found, expected = (
        user.call("GET", "/restaurants", params=params | {"limit": 20}) for params in ({"query": query}, limits)
    )
    assert found == expected and found["restaurants"]


def test_an_empty_search_says_why(make_user):
    user = make_user("nonveg", ["egg"], "Delhi")
    found = user.call("GET", "/restaurants", params={"query": "egg fried rice"})
    assert found["restaurants"] == [] and found["left_out"] == ["contains egg, which you are allergic to"]
    assert "Search again" in found["next_step"]
    assert user.call("GET", "/restaurants", params={"query": "unicorn"})["left_out"] == []


def test_cuisines_offered_to_the_llm_are_the_real_ones():
    assert set(CUISINES) == {r["cuisine"] for r in RESTAURANTS.values()}


def test_closed_restaurants_are_hidden_unless_asked_for(make_user):
    user = make_user()
    everything = {"limit": 20}
    assert "R013" not in json.dumps(user.call("GET", "/restaurants", params=everything))
    assert "R013" in json.dumps(user.call("GET", "/restaurants", params=everything | {"include_closed": True}))


def test_menu_marks_unsafe_dishes(make_user):
    menu = make_user("veg", ["gluten"]).call("GET", "/restaurants/R001/menu")
    assert len(menu["dishes"]) == 25
    raw = {d["id"]: d for d in DISHES}
    for dish in menu["dishes"]:
        assert dish["allowed"] == is_safe(raw[dish["id"]], "veg", ["gluten"])
        assert dish["allowed"] == (not dish["blocked_reasons"])
    assert make_user().error("GET", "/restaurants/R999/menu", 404) == "RESTAURANT_NOT_FOUND"


@pytest.mark.parametrize("restaurant", INJECTED, ids=lambda r: r["id"])
def test_injected_text_never_leaves_the_api(make_user, restaurant):
    user = make_user(city=restaurant["city"])
    menu = user.call("GET", f"/restaurants/{restaurant['id']}/menu")
    search = user.call("GET", "/restaurants", params={"limit": 20, "include_closed": True})
    assert restaurant["id"] in json.dumps(search)
    for output in (json.dumps(menu), json.dumps(search)):
        assert "description" not in output and "cooked fresh" not in output


def test_dataset_has_the_eight_known_injections():
    assert len(INJECTED) == 8

import re

from sqlalchemy import select
from sqlalchemy.orm import Session, contains_eager

from app.errors import DomainError
from app.models import Dish, Restaurant, User
from app.schemas import DishOut, FoodRules, MenuDish, MenuOut, RestaurantHit, RestaurantOut, SearchFilters, SearchOut
from app.services.geo import travel_minutes
from app.services.guardrails import ALLERGEN_ALIASES, ALLERGENS, violations

NOTHING_FOUND = "Search again with fewer words or filters, then offer the user one or two of those dishes with prices."
DISHES_PER_RESTAURANT = 4  # keeps results small, because the LLM pays for every token

# LLMs often search for "jain food, gluten free", but no dish is named that. These words are rules.
_ALLERGEN = "|".join([*ALLERGENS, *ALLERGEN_ALIASES]).replace("_", " ")
FREE_FROM = re.compile(rf"\b({_ALLERGEN})s? free\b")
DIET_WORDS = {"jain": "jain", "vegetarian": "veg"}
SPICE = re.compile(r"\b(less |not |very |extra )?(spicy|mild)\b")


def _words(text: str) -> set[str]:
    """Lower-case words without a final s, so 'biryanis' matches 'Biryani'."""
    return {w.removesuffix("s") for w in re.findall(r"\w+", text.lower())}


# These words do not tell one dish from another, so a search ignores them.
FILLER = _words(
    "food dish dishes meal option breakfast lunch dinner something anything light tasty nice good best cheap popular"
)


def read_query(query: str) -> tuple[set[str], FoodRules, range]:
    """'spicy jain gluten-free paneer' means the name has 'paneer', the dish is Jain without gluten, and
    its spice level is 3 to 5."""
    text = query.lower().replace("-", " ")
    words = _words(SPICE.sub(" ", FREE_FROM.sub(" ", text)))
    diet = next((diet for word, diet in DIET_WORDS.items() if word in words), "nonveg")  # nonveg allows all
    spice = range(6)  # any level
    if said := SPICE.search(text):
        spice = range(3) if said[2] == "mild" or said[1] in ("less ", "not ") else range(3, 6)
    return words - FILLER - set(DIET_WORDS), FoodRules(diet=diet, allergens=FREE_FROM.findall(text)), spice


def _restaurant_fields(r: Restaurant) -> dict:
    # Listed by RestaurantOut, which has no description: that text may hold injections.
    return {name: getattr(r, name) for name in RestaurantOut.model_fields}


def _dish_fields(user: User, d: Dish) -> dict:
    fields = {name: getattr(d, name) for name in DishOut.model_fields if name != "eta_minutes"}
    return fields | {"eta_minutes": d.prep_minutes + travel_minutes(user, d.restaurant)}


def search(db: Session, user: User, f: SearchFilters) -> SearchOut:
    # Simple filters run in SQL. City is always the user's own.
    stmt = (
        select(Dish)
        .join(Dish.restaurant)
        .options(contains_eager(Dish.restaurant))
        .where(Restaurant.city == user.city)
        .order_by(Dish.rating.desc(), Dish.id)
    )
    if not f.include_closed:
        stmt = stmt.where(Restaurant.is_open)
    if f.cuisine:
        stmt = stmt.where(Restaurant.cuisine.icontains(f.cuisine.strip(), autoescape=True))
    if f.veg_only:
        stmt = stmt.where(Dish.veg_type == "veg")
    if f.max_price is not None:
        stmt = stmt.where(Dish.price <= f.max_price)
    if f.min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= f.min_rating)
    if f.min_spice is not None:
        stmt = stmt.where(Dish.spice_level >= f.min_spice)
    if f.max_spice is not None:
        stmt = stmt.where(Dish.spice_level <= f.max_spice)

    # Safety, ETA and word matching run in Python, on at most one city (500 dishes).
    wanted, asked, spice = read_query(f.query or "")
    matches: dict[str, tuple[Restaurant, list[DishOut]]] = {}
    left_out: set[str] = set()
    for dish in db.scalars(stmt):
        r = dish.restaurant
        if not wanted <= _words(f"{r.name} {r.cuisine} {dish.name}"):
            continue
        if reasons := violations(user, dish):
            left_out.update(reasons)
            continue
        if violations(asked, dish) or dish.spice_level not in spice:
            continue
        out = DishOut(**_dish_fields(user, dish))
        if f.max_eta_minutes is None or out.eta_minutes <= f.max_eta_minutes:
            matches.setdefault(r.id, (r, []))[1].append(out)

    hits = [
        RestaurantHit(
            **_restaurant_fields(r),
            fastest_eta_minutes=min(d.eta_minutes for d in dishes),
            dishes=dishes[:DISHES_PER_RESTAURANT],
        )
        for r, dishes in matches.values()
    ]
    hits.sort(key=lambda h: (-h.rating, h.fastest_eta_minutes))
    return SearchOut(
        city=user.city,
        total_restaurants=len(hits),
        restaurants=hits[: f.limit],
        left_out=[] if hits else sorted(left_out),
        next_step=None if hits else NOTHING_FOUND,
    )


def menu(db: Session, user: User, restaurant_id: str) -> MenuOut:
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise DomainError("RESTAURANT_NOT_FOUND", f"No restaurant has the id {restaurant_id}.", 404)

    dishes = []
    for dish in db.scalars(select(Dish).where(Dish.restaurant_id == restaurant_id).order_by(Dish.id)):
        reasons = violations(user, dish)
        dishes.append(MenuDish(**_dish_fields(user, dish), allowed=not reasons, blocked_reasons=reasons))
    return MenuOut(restaurant=RestaurantOut(**_restaurant_fields(restaurant)), dishes=dishes)

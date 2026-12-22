import re

from sqlalchemy import select
from sqlalchemy.orm import Session, contains_eager

from app.errors import DomainError
from app.models import Dish, Restaurant, User
from app.schemas import DishOut, MenuDish, MenuOut, RestaurantHit, RestaurantOut, SearchFilters, SearchOut
from app.services.geo import travel_minutes
from app.services.guardrails import violations

DISHES_PER_RESTAURANT = 4  # keeps results small, because the LLM pays for every token


def _words(text: str) -> set[str]:
    """Lower-case words without a final s, so 'biryanis' matches 'Biryani'."""
    return {w.removesuffix("s") for w in re.findall(r"\w+", text.lower())}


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
    wanted = _words(f.query or "")
    matches: dict[str, tuple[Restaurant, list[DishOut]]] = {}
    for dish in db.scalars(stmt):
        r = dish.restaurant
        if violations(user, dish) or not wanted <= _words(f"{r.name} {r.cuisine} {dish.name}"):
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
    return SearchOut(city=user.city, total_restaurants=len(hits), restaurants=hits[: f.limit])


def menu(db: Session, user: User, restaurant_id: str) -> MenuOut:
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise DomainError("RESTAURANT_NOT_FOUND", f"No restaurant has the id {restaurant_id}.", 404)

    dishes = []
    for dish in db.scalars(select(Dish).where(Dish.restaurant_id == restaurant_id).order_by(Dish.id)):
        reasons = violations(user, dish)
        dishes.append(MenuDish(**_dish_fields(user, dish), allowed=not reasons, blocked_reasons=reasons))
    return MenuOut(restaurant=RestaurantOut(**_restaurant_fields(restaurant)), dishes=dishes)

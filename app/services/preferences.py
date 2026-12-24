"""What a user usually orders, counted from their past orders. No AI, and nothing extra is stored."""

from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.errors import DomainError
from app.models import Dish, Order, User
from app.schemas import UsualDish, UsualOut
from app.services.cart import check_orderable

LAST_ORDERS = 30
FAVOURITES = 3


def _describe(db: Session, user: User, dish_id: str, quantities: Counter[int]) -> UsualDish:
    dish = db.get(Dish, dish_id)
    problem = None
    try:
        check_orderable(user, dish)  # the user may have a new allergy, or the restaurant may be closed
    except DomainError as error:
        problem = error.message
    return UsualDish(
        dish_id=dish.id,
        name=dish.name,
        restaurant_name=dish.restaurant.name,
        price=dish.price,
        times_ordered=quantities.total(),
        usual_quantity=quantities.most_common(1)[0][0],
        problem=problem,
    )


def usual(db: Session, user: User) -> UsualOut:
    orders = db.scalars(
        select(Order)
        .where(Order.user_id == user.id, Order.cancelled_at.is_(None))
        .options(joinedload(Order.restaurant), selectinload(Order.items))
        .order_by(Order.placed_at.desc())
        .limit(LAST_ORDERS)
    ).all()
    quantities: dict[str, Counter[int]] = {}  # dish id -> how often each quantity was ordered
    for order in orders:
        for item in order.items:
            quantities.setdefault(item.dish_id, Counter())[item.quantity] += 1

    # Most often first. Sorting keeps equal ones in place, so a tie goes to the most recent dish.
    favourites = sorted(quantities, key=lambda dish_id: -quantities[dish_id].total())[:FAVOURITES]
    cuisines = Counter(order.restaurant.cuisine for order in orders)
    return UsualOut(
        dishes=[_describe(db, user, dish_id, quantities[dish_id]) for dish_id in favourites],
        favourite_cuisine=cuisines.most_common(1)[0][0] if cuisines else None,
    )

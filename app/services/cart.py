from sqlalchemy import delete, select
from sqlalchemy.orm import Session, joinedload

from app.errors import DomainError
from app.models import CartItem, Dish, User
from app.schemas import AddItemIn, CartLine, CartOut
from app.services.geo import travel_minutes
from app.services.guardrails import violations

MAX_QUANTITY = 50


def lock_user(db: Session, user: User) -> None:
    """Make parallel requests from one user wait in line. Released on commit."""
    db.execute(select(User.id).where(User.id == user.id).with_for_update())


def load_items(db: Session, user: User) -> list[CartItem]:
    stmt = (
        select(CartItem)
        .where(CartItem.user_id == user.id)
        .options(joinedload(CartItem.dish).joinedload(Dish.restaurant))
        .order_by(CartItem.dish_id)
        .execution_options(populate_existing=True)
    )
    return list(db.scalars(stmt))


def check_orderable(user: User, dish: Dish) -> None:
    """Runs when a dish is added, and again at preview and at order time."""
    restaurant = dish.restaurant
    if restaurant.city != user.city:
        raise DomainError("WRONG_CITY", f"{restaurant.name} is in {restaurant.city}, not {user.city}.")
    if not restaurant.is_open:
        raise DomainError("RESTAURANT_CLOSED", f"{restaurant.name} is closed and cannot take orders.")
    if reasons := violations(user, dish):
        raise DomainError("UNSAFE_DISH", f"{dish.name} {' and '.join(reasons)}.", dish_id=dish.id, reasons=reasons)


def summarise(user: User, items: list[CartItem]) -> CartOut:
    if not items:
        return CartOut(budget=user.budget)
    restaurant = items[0].dish.restaurant
    lines = [
        CartLine(
            dish_id=i.dish_id,
            name=i.dish.name,
            unit_price=i.dish.price,
            quantity=i.quantity,
            line_total=i.dish.price * i.quantity,
        )
        for i in items
    ]
    total = sum(line.line_total for line in lines)
    return CartOut(
        restaurant_id=restaurant.id,
        restaurant_name=restaurant.name,
        items=lines,
        total=total,
        # The kitchen cooks dishes together, so the slowest one decides.
        eta_minutes=max(i.dish.prep_minutes for i in items) + travel_minutes(user, restaurant),
        budget=user.budget,
        over_budget=total > user.budget,
    )


def view(db: Session, user: User) -> CartOut:
    return summarise(user, load_items(db, user))


def add_item(db: Session, user: User, data: AddItemIn) -> CartOut:
    dish = db.get(Dish, data.dish_id)
    if dish is None:
        raise DomainError("DISH_NOT_FOUND", f"No dish has the id {data.dish_id}.", 404)
    check_orderable(user, dish)

    lock_user(db, user)
    items = load_items(db, user)
    if items and items[0].dish.restaurant_id != dish.restaurant_id:
        if not data.replace_cart:
            raise DomainError(
                "DIFFERENT_RESTAURANT",
                f"The cart has food from {items[0].dish.restaurant.name}. One order can use only one "
                "restaurant. Ask the user before replacing the cart.",
            )
        for item in items:
            db.delete(item)
        items = []

    existing = next((i for i in items if i.dish_id == dish.id), None)
    quantity = data.quantity + (existing.quantity if existing else 0)
    if quantity > MAX_QUANTITY:
        raise DomainError("TOO_MANY", f"The limit is {MAX_QUANTITY} of one dish.")
    if existing:
        existing.quantity = quantity
    else:
        db.add(CartItem(user_id=user.id, dish_id=dish.id, quantity=quantity))
    db.commit()
    return view(db, user)


def set_quantity(db: Session, user: User, dish_id: str, quantity: int) -> CartOut:
    lock_user(db, user)
    item = db.get(CartItem, (user.id, dish_id), populate_existing=True)
    if item is None:
        raise DomainError("NOT_IN_CART", f"Dish {dish_id} is not in the cart.", 404)
    if quantity == 0:
        db.delete(item)
    else:
        check_orderable(user, item.dish)
        item.quantity = quantity
    db.commit()
    return view(db, user)


def clear(db: Session, user: User) -> CartOut:
    lock_user(db, user)
    db.execute(delete(CartItem).where(CartItem.user_id == user.id))
    db.commit()
    return CartOut(budget=user.budget)

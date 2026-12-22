import hashlib
import json
from datetime import timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.errors import DomainError
from app.models import CartItem, Confirmation, Order, OrderItem, User, utcnow
from app.schemas import CartLine, CartOut, OrderOut, PlaceOut, PreviewOut, StatusChange
from app.services.cart import check_orderable, load_items, lock_user, summarise
from app.services.simulator import CANCELLABLE, timeline


def _checked_cart(db: Session, user: User) -> CartOut:
    """The cart, after re-checking every rule: a profile or restaurant may have changed."""
    items = load_items(db, user)
    if not items:
        raise DomainError("CART_EMPTY", "The cart is empty.")
    for item in items:
        check_orderable(user, item.dish)
    return summarise(user, items)


def _fingerprint(user: User, cart: CartOut) -> str:
    """Changes if any dish, quantity, price or the address changes."""
    lines = [(i.dish_id, i.quantity, i.unit_price) for i in cart.items]
    content = json.dumps([lines, cart.total, user.address, user.lat, user.lng])
    return hashlib.sha256(content.encode()).hexdigest()


def _new_confirmation(db: Session, user: User, cart: CartOut, step: int) -> Confirmation:
    # Only the newest confirmation may work, so cancel the older ones.
    db.execute(
        update(Confirmation)
        .where(Confirmation.user_id == user.id, Confirmation.used_at.is_(None))
        .values(used_at=utcnow())
    )
    expires = utcnow() + timedelta(minutes=settings.confirmation_minutes)
    confirmation = Confirmation(
        user_id=user.id, fingerprint=_fingerprint(user, cart), step=step, expires_at=expires
    )
    db.add(confirmation)
    db.flush()
    return confirmation


def preview(db: Session, user: User) -> PreviewOut:
    lock_user(db, user)
    cart = _checked_cart(db, user)
    confirmation = _new_confirmation(db, user, cart, step=1)
    db.commit()

    message = "Show this to the user and wait for a clear yes before calling place_order."
    if cart.over_budget:
        message += f" Tell them the total is above their usual budget of ₹{user.budget}."
    return PreviewOut(
        confirmation_id=confirmation.id,
        expires_at=confirmation.expires_at,
        cart=cart,
        delivery_address=user.address,
        needs_second_confirmation=cart.total > settings.high_value_limit,
        message=message,
    )


def place(db: Session, user: User, confirmation_id: str) -> PlaceOut:
    lock_user(db, user)
    confirmation = db.get(Confirmation, confirmation_id, populate_existing=True)

    # Someone else's id gets the same answer as an invented one.
    if confirmation is None or confirmation.user_id != user.id:
        raise DomainError("CONFIRMATION_INVALID", "Unknown confirmation id. Call preview_order first.")
    if confirmation.used_at is not None:
        raise DomainError("CONFIRMATION_USED", "This confirmation was already used or replaced. Preview again.")
    if confirmation.expires_at <= utcnow():
        raise DomainError("CONFIRMATION_EXPIRED", "This confirmation has expired. Preview the order again.")

    cart = _checked_cart(db, user)
    if _fingerprint(user, cart) != confirmation.fingerprint:
        raise DomainError("CART_CHANGED", "The cart or address changed after the preview. Preview again.")

    if cart.total > settings.high_value_limit and confirmation.step == 1:
        second = _new_confirmation(db, user, cart, step=2)
        db.commit()
        return PlaceOut(
            result="second_confirmation_required",
            confirmation_id=second.id,
            message=f"Nothing is ordered yet. The total is ₹{cart.total}, above ₹{settings.high_value_limit}. "
            "Ask the user again, and call place_order with this new id only if they say yes.",
        )

    confirmation.used_at = utcnow()
    order = Order(
        user_id=user.id,
        restaurant_id=cart.restaurant_id,
        confirmation_id=confirmation.id,
        address=user.address,
        total=cart.total,
        eta_minutes=cart.eta_minutes,
        items=[
            OrderItem(dish_id=i.dish_id, name=i.name, unit_price=i.unit_price, quantity=i.quantity)
            for i in cart.items
        ],
    )
    db.add(order)
    db.execute(delete(CartItem).where(CartItem.user_id == user.id))
    db.commit()
    return PlaceOut(result="placed", message="The order is placed.", order=describe(order))


def describe(order: Order) -> OrderOut:
    steps = timeline(order.placed_at, order.cancelled_at, utcnow())
    status = steps[-1][0]
    return OrderOut(
        id=order.id,
        status=status,
        restaurant_name=order.restaurant.name,
        items=[
            CartLine(
                dish_id=i.dish_id,
                name=i.name,
                unit_price=i.unit_price,
                quantity=i.quantity,
                line_total=i.unit_price * i.quantity,
            )
            for i in order.items
        ],
        total=order.total,
        delivery_address=order.address,
        eta_minutes=order.eta_minutes,
        placed_at=order.placed_at,
        timeline=[StatusChange(status=name, at=at) for name, at in steps],
        can_cancel=status in CANCELLABLE,
    )


def _latest_first(user: User):
    return select(Order).where(Order.user_id == user.id).order_by(Order.placed_at.desc())


def _find(db: Session, user: User, order_id: str | None) -> Order:
    """One of this user's orders, or their latest one if no id is given."""
    stmt = _latest_first(user).limit(1)
    if order_id:
        stmt = stmt.where(Order.id == order_id)
    order = db.scalar(stmt)
    if order is None:
        raise DomainError("ORDER_NOT_FOUND", "You have no such order.", 404)
    return order


def track(db: Session, user: User, order_id: str | None = None) -> OrderOut:
    return describe(_find(db, user, order_id))


def history(db: Session, user: User, limit: int = 20) -> list[OrderOut]:
    return [describe(o) for o in db.scalars(_latest_first(user).limit(limit))]


def cancel(db: Session, user: User, order_id: str) -> OrderOut:
    lock_user(db, user)
    order = _find(db, user, order_id)
    status = describe(order).status
    if status not in CANCELLABLE:
        raise DomainError("CANNOT_CANCEL", f"This order is {status}, so it can no longer be cancelled.")
    order.cancelled_at = utcnow()
    db.commit()
    return describe(order)

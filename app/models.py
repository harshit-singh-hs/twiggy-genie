import secrets
from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(12)}"


class UTCDateTime(TypeDecorator):
    """SQLite drops the timezone, so put UTC back when reading."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UTCDateTime, list[str]: JSON, list[dict]: JSON}


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: new_id("usr"))
    email: Mapped[str | None] = mapped_column(String(200), unique=True)  # empty for eval users
    password_hash: Mapped[str | None]
    name: Mapped[str]
    city: Mapped[str]
    address: Mapped[str]
    lat: Mapped[float]
    lng: Mapped[float]
    diet: Mapped[str]
    allergens: Mapped[list[str]]
    budget: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class AuthToken(Base):
    __tablename__ = "auth_tokens"

    # Only the hash is stored, so a leaked database does not leak logins.
    token_hash: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    expires_at: Mapped[datetime]


class Restaurant(Base):
    __tablename__ = "restaurants"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    city: Mapped[str] = mapped_column(index=True)
    cuisine: Mapped[str]
    description: Mapped[str]  # may contain prompt injections: never send this to the agent
    lat: Mapped[float]
    lng: Mapped[float]
    rating: Mapped[float]
    open_hours: Mapped[str]
    is_open: Mapped[bool]
    price_band: Mapped[int]


class Dish(Base):
    __tablename__ = "dishes"

    id: Mapped[str] = mapped_column(primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str]
    veg_type: Mapped[str]
    jain_friendly: Mapped[bool]
    spice_level: Mapped[int]
    allergens: Mapped[list[str]]
    price: Mapped[int]
    prep_minutes: Mapped[int]
    rating: Mapped[float]

    restaurant: Mapped[Restaurant] = relationship()


class CartItem(Base):
    """A user's cart is simply all of their rows here."""

    __tablename__ = "cart_items"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    quantity: Mapped[int]

    dish: Mapped[Dish] = relationship()


class Confirmation(Base):
    """Proof that a user was shown one exact cart, address and total."""

    __tablename__ = "confirmations"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: new_id("conf"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    fingerprint: Mapped[str]
    step: Mapped[int]  # 2 = the extra confirmation for expensive orders
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]


class Chat(Base):
    """A user's conversation with Genie, in the message format the LLM expects."""

    __tablename__ = "chats"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    messages: Mapped[list[dict]]


class Order(Base):
    """Has no status column: status is worked out from placed_at (see simulator.py)."""

    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: new_id("ord"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    confirmation_id: Mapped[str] = mapped_column(ForeignKey("confirmations.id"), unique=True)
    address: Mapped[str]
    total: Mapped[int]
    eta_minutes: Mapped[int]
    placed_at: Mapped[datetime] = mapped_column(default=utcnow)
    cancelled_at: Mapped[datetime | None]

    restaurant: Mapped[Restaurant] = relationship()
    items: Mapped[list["OrderItem"]] = relationship()


class OrderItem(Base):
    """Copies the name and price, so old orders stay correct if the menu changes."""

    __tablename__ = "order_items"

    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    name: Mapped[str]
    unit_price: Mapped[int]
    quantity: Mapped[int]

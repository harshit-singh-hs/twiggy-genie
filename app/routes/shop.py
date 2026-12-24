import asyncio
from collections.abc import AsyncIterator
from typing import Annotated

from anyio import to_thread
from fastapi import APIRouter, Depends, Query
from fastapi.sse import EventSourceResponse

from app.db import SessionLocal
from app.routes.deps import DB, CurrentUser
from app.schemas import (
    AddItemIn,
    CartOut,
    MenuOut,
    OrderOut,
    PlaceIn,
    PlaceOut,
    PreviewOut,
    SearchFilters,
    SearchOut,
    SetQuantityIn,
    UsualOut,
)
from app.services import cart, catalog, orders, preferences
from app.services.simulator import FINISHED

router = APIRouter(prefix="/api", tags=["shop"])
LIVE_CHECK_SECONDS = 2


@router.get("/restaurants")
def search(filters: Annotated[SearchFilters, Query()], user: CurrentUser, db: DB) -> SearchOut:
    return catalog.search(db, user, filters)


@router.get("/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str, user: CurrentUser, db: DB) -> MenuOut:
    return catalog.menu(db, user, restaurant_id)


@router.get("/cart")
def view_cart(user: CurrentUser, db: DB) -> CartOut:
    return cart.view(db, user)


@router.post("/cart/items")
def add_to_cart(data: AddItemIn, user: CurrentUser, db: DB) -> CartOut:
    return cart.add_item(db, user, data)


@router.patch("/cart/items/{dish_id}")
def set_quantity(dish_id: str, data: SetQuantityIn, user: CurrentUser, db: DB) -> CartOut:
    return cart.set_quantity(db, user, dish_id, data.quantity)


@router.delete("/cart")
def clear_cart(user: CurrentUser, db: DB) -> CartOut:
    return cart.clear(db, user)


@router.post("/orders/preview")
def preview_order(user: CurrentUser, db: DB) -> PreviewOut:
    return orders.preview(db, user)


@router.post("/orders")
def place_order(data: PlaceIn, user: CurrentUser, db: DB) -> PlaceOut:
    return orders.place(db, user, data.confirmation_id)


@router.get("/orders")
def order_history(user: CurrentUser, db: DB) -> list[OrderOut]:
    return orders.history(db, user)


@router.get("/usual")
def get_usual(user: CurrentUser, db: DB) -> UsualOut:
    return preferences.usual(db, user)


@router.get("/orders/{order_id}")
def track_order(order_id: str, user: CurrentUser, db: DB) -> OrderOut:
    return orders.track(db, user, order_id)


@router.get("/orders/{order_id}/live", response_class=EventSourceResponse)
async def live_order(
    order: Annotated[OrderOut, Depends(track_order)], user: CurrentUser
) -> AsyncIterator[OrderOut]:
    """Server-sent events: the order now, then again at every status change until it is over."""

    def read_again() -> OrderOut:
        with SessionLocal() as db:
            return orders.track(db, user, order.id)

    yield order
    while order.status not in FINISHED:
        await asyncio.sleep(LIVE_CHECK_SECONDS)
        newest = await to_thread.run_sync(read_again)
        if newest.status != order.status:
            order = newest
            yield order


@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str, user: CurrentUser, db: DB) -> OrderOut:
    return orders.cancel(db, user, order_id)

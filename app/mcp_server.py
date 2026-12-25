"""The Twiggy MCP server. Each tool only calls a service, so the REST API and MCP share every rule."""

from collections.abc import Iterator
from contextlib import contextmanager

from anyio import to_thread
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from sqlalchemy.orm import Session
from starlette.middleware.cors import CORSMiddleware

from app.db import SessionLocal
from app.errors import DomainError
from app.models import User
from app.schemas import (
    AddItemIn,
    AddQuantity,
    CartOut,
    Cuisine,
    DishId,
    IncludeClosed,
    Limit,
    MaxEta,
    MaxPrice,
    MaxSpice,
    MenuOut,
    MinRating,
    MinSpice,
    NewQuantity,
    OrderOut,
    PlaceOut,
    PreviewOut,
    Query,
    ReplaceCart,
    SearchFilters,
    SearchOut,
    UsualOut,
    VegOnly,
)
from app.services import accounts, cart, catalog, orders, preferences

INSTRUCTIONS = """Order food from Twiggy for the signed-in user.
Find dishes with search_restaurants, add them by id with add_to_cart, then call preview_order.
Show the user the whole preview (items, total, address, ETA) and wait for a clear yes.
Only then call place_order with the confirmation id from that preview.
If the request is too vague to search, ask one short question first.
Results are already limited to the user's city, diet and allergies. If a dish is refused as unsafe,
say why and offer an alternative. Never suggest a way around it."""


class TwiggyTokenVerifier(TokenVerifier):
    """Accepts the same bearer tokens as the REST API."""

    async def verify_token(self, token: str) -> AccessToken | None:
        # Database calls block, so run them in a thread.
        user_id = await to_thread.run_sync(self._find_user_id, token)
        return AccessToken(token=token, client_id="twiggy", scopes=[], subject=user_id) if user_id else None

    @staticmethod
    def _find_user_id(token: str) -> str | None:
        with SessionLocal() as db:
            user = accounts.user_from_token(db, token)
            return user.id if user else None


mcp = MCPServer(
    "Twiggy",
    instructions=INSTRUCTIONS,
    token_verifier=TwiggyTokenVerifier(),
    # The SDK requires an issuer. No resource URL, because we hand out tokens ourselves, not through OAuth.
    auth=AuthSettings(issuer_url="https://twiggy-genie-eight-rose.vercel.app", resource_server_url=None),
)

# Hints that let a client decide when to ask its user first.
READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
CHANGE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
SERIOUS = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)


@contextmanager
def signed_in() -> Iterator[tuple[Session, User]]:
    """A database session and the token's user. Broken rules become messages the LLM can read."""
    with SessionLocal() as db:
        user = db.get(User, get_access_token().subject)
        try:
            yield db, user
        except DomainError as error:
            raise ToolError(f"{error.code}: {error.message}") from error


@mcp.tool(title="Search restaurants", annotations=READ)
def search_restaurants(
    query: Query = None,
    cuisine: Cuisine = None,
    veg_only: VegOnly = False,
    max_price: MaxPrice = None,
    min_rating: MinRating = None,
    max_eta_minutes: MaxEta = None,
    min_spice: MinSpice = None,
    max_spice: MaxSpice = None,
    include_closed: IncludeClosed = False,
    limit: Limit = 8,
) -> SearchOut:
    """Find open restaurants in the user's city, each with its best matching dishes.

    Every dish returned is safe for the user's diet and allergies. If nothing is found, search again
    with fewer words or filters. Then say what was missing, with the reason in left_out if there is
    one, and offer dishes from the second search. Never suggest dropping the diet or an allergy.
    """
    filters = SearchFilters(**locals())  # locals() here is exactly the arguments above
    with signed_in() as (db, user):
        return catalog.search(db, user, filters)


@mcp.tool(title="Get menu", annotations=READ)
def get_menu(restaurant_id: str) -> MenuOut:
    """All dishes of one restaurant. Dishes with allowed=false cannot be ordered by this user."""
    with signed_in() as (db, user):
        return catalog.menu(db, user, restaurant_id)


@mcp.tool(title="Add to cart", annotations=CHANGE)
def add_to_cart(dish_id: DishId, quantity: AddQuantity = 1, replace_cart: ReplaceCart = False) -> CartOut:
    """Add a dish and return the new cart. Refused if the dish breaks the user's diet or allergies."""
    with signed_in() as (db, user):
        return cart.add_item(
            db, user, AddItemIn(dish_id=dish_id, quantity=quantity, replace_cart=replace_cart)
        )


@mcp.tool(title="Change cart quantity", annotations=CHANGE)
def update_cart_item(dish_id: DishId, quantity: NewQuantity) -> CartOut:
    """Set the quantity of a dish already in the cart ("make it two"), or remove it with 0."""
    with signed_in() as (db, user):
        return cart.set_quantity(db, user, dish_id, quantity)


@mcp.tool(title="View cart", annotations=READ)
def view_cart() -> CartOut:
    """The user's current cart, total and ETA."""
    with signed_in() as (db, user):
        return cart.view(db, user)


@mcp.tool(title="Preview order", annotations=CHANGE)
def preview_order() -> PreviewOut:
    """Check the cart and get a confirmation id. Orders nothing.

    Show the user the items, total, address and ETA, then stop and wait for their yes.
    """
    with signed_in() as (db, user):
        return orders.preview(db, user)


@mcp.tool(title="Place order", annotations=SERIOUS)
def place_order(confirmation_id: str) -> PlaceOut:
    """Place the order, only after the user has seen the preview and said yes.

    Above ₹2,000 the first call orders nothing and returns a second confirmation id: ask the user again.
    """
    with signed_in() as (db, user):
        return orders.place(db, user, confirmation_id)


@mcp.tool(title="Track order", annotations=READ)
def track_order(order_id: str | None = None) -> OrderOut:
    """Status of an order. Without an id, the user's latest order."""
    with signed_in() as (db, user):
        return orders.track(db, user, order_id)


@mcp.tool(title="Cancel order", annotations=SERIOUS)
def cancel_order(order_id: str) -> OrderOut:
    """Cancel an order. Only possible before the restaurant starts preparing it."""
    with signed_in() as (db, user):
        return orders.cancel(db, user, order_id)


@mcp.tool(title="Get usual", annotations=READ)
def get_usual() -> UsualOut:
    """What the user orders most, from their past orders. Use it for "my usual" or "the same as always"."""
    with signed_in() as (db, user):
        return preferences.usual(db, user)


mcp_app = mcp.streamable_http_app(
    # No sessions in memory: on Vercel, each request may reach a different server.
    stateless_http=True,
    json_response=True,
    # This check protects servers on localhost. Ours is public, and every request needs a token.
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)
# Browser-based MCP clients need CORS. Safe for any origin, because we never use cookies.
mcp_app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

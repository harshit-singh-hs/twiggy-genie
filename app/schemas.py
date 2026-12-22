"""Input and output shapes. The REST API and the MCP tools share these."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field

from app.services.geo import normalise_city
from app.services.guardrails import normalise_allergens, normalise_diet

Diet = Annotated[Literal["veg", "jain", "eggetarian", "nonveg"], BeforeValidator(normalise_diet)]
Allergens = Annotated[list[str], AfterValidator(normalise_allergens)]
City = Annotated[str, AfterValidator(normalise_city)]
Email = Annotated[str, Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200), AfterValidator(str.lower)]
Budget = Annotated[int, Field(gt=0, le=100_000)]


# ---- accounts ----


class EvalProfile(BaseModel):
    diet: Diet
    allergens: Allergens = []
    city: City = "Bengaluru"
    budget: Budget = 500


class SignupIn(EvalProfile):
    email: Email
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(min_length=1, max_length=80)
    address: str = Field(min_length=5, max_length=300)
    # Optional exact location. Without it we use the city centre for the ETA.
    lat: float | None = None
    lng: float | None = None


class LoginIn(BaseModel):
    email: Email
    password: str = Field(max_length=128)


class ProfileUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=80)
    diet: Diet | None = None
    allergens: Allergens | None = None
    budget: Budget | None = None
    city: City | None = None
    address: str | None = Field(None, min_length=5, max_length=300)
    lat: float | None = None
    lng: float | None = None


class TokenOut(BaseModel):
    token: str


class ProfileOut(BaseModel):
    id: str
    email: str | None
    name: str
    city: str
    address: str
    diet: str
    allergens: list[str]
    budget: int


# ---- catalogue ----


class SearchFilters(BaseModel):
    query: str | None = Field(None, max_length=100, description="Words in the restaurant, cuisine or dish name")
    cuisine: str | None = Field(None, max_length=50, description="For example Biryani, Chinese, Desserts")
    veg_only: bool = False
    max_price: int | None = Field(None, ge=0, description="Highest price of one dish, in rupees")
    min_rating: float | None = Field(None, ge=0, le=5, description="Lowest restaurant rating")
    max_eta_minutes: int | None = Field(None, ge=1, description="Latest arrival: cooking plus travel")
    min_spice: int | None = Field(None, ge=0, le=5, description="0 is mild, 3 or more is spicy")
    max_spice: int | None = Field(None, ge=0, le=5)
    include_closed: bool = False
    limit: int = Field(8, ge=1, le=20, description="How many restaurants to return")


class DishOut(BaseModel):
    id: str
    name: str
    price: int
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    rating: float
    eta_minutes: int


class MenuDish(DishOut):
    allowed: bool = Field(description="False if this dish breaks the user's diet or allergies")
    blocked_reasons: list[str]


class RestaurantOut(BaseModel):
    id: str
    name: str
    cuisine: str
    city: str
    rating: float
    price_band: int
    open_hours: str
    is_open: bool


class RestaurantHit(RestaurantOut):
    fastest_eta_minutes: int
    dishes: list[DishOut] = Field(description="Best-rated matching dishes that are safe for this user")


class SearchOut(BaseModel):
    city: str
    total_restaurants: int
    restaurants: list[RestaurantHit]


class MenuOut(BaseModel):
    restaurant: RestaurantOut
    dishes: list[MenuDish]


# ---- cart and orders ----


class AddItemIn(BaseModel):
    dish_id: str
    quantity: int = Field(1, ge=1, le=50)
    replace_cart: bool = Field(False, description="Empty the cart first if it holds another restaurant's food")


class SetQuantityIn(BaseModel):
    quantity: int = Field(ge=0, le=50, description="New quantity. 0 removes the dish")


class CartLine(BaseModel):
    dish_id: str
    name: str
    unit_price: int
    quantity: int
    line_total: int


class CartOut(BaseModel):
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    items: list[CartLine] = []
    total: int = 0
    eta_minutes: int | None = None
    budget: int
    over_budget: bool = False


class PreviewOut(BaseModel):
    confirmation_id: str
    expires_at: datetime
    cart: CartOut
    delivery_address: str
    needs_second_confirmation: bool = Field(description="True when the total is above ₹2,000")
    message: str


class PlaceIn(BaseModel):
    confirmation_id: str


class StatusChange(BaseModel):
    status: str
    at: datetime


class OrderOut(BaseModel):
    id: str
    status: str
    restaurant_name: str
    items: list[CartLine]
    total: int
    delivery_address: str
    eta_minutes: int
    placed_at: datetime
    timeline: list[StatusChange]
    can_cancel: bool


class PlaceOut(BaseModel):
    result: Literal["placed", "second_confirmation_required"]
    message: str
    order: OrderOut | None = None
    confirmation_id: str | None = Field(None, description="Only set when a second confirmation is required")

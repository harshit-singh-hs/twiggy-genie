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


class FoodRules(BaseModel):
    diet: Diet
    allergens: Allergens = []


class EvalProfile(FoodRules):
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


# Named types, so the REST API and the MCP tool share the same limits and descriptions.
Query = Annotated[
    str | None,
    Field(
        max_length=100,
        description="Only words from a restaurant, cuisine or dish name, like 'paneer'. "
        "Never diet or allergy words: those are already applied",
    ),
]
CUISINES = ("Biryani", "Chinese", "Desserts", "Healthy", "North Indian", "Seafood", "South Indian", "Street Food")
Cuisine = Annotated[str | None, Field(max_length=50, description=f"One of: {', '.join(CUISINES)}")]
VegOnly = Annotated[bool, Field(description="Only vegetarian dishes. The user's own diet always applies")]
MaxPrice = Annotated[int | None, Field(ge=0, description="Highest price of one dish, in rupees")]
MinRating = Annotated[float | None, Field(ge=0, le=5, description="Lowest restaurant rating")]
MaxEta = Annotated[int | None, Field(ge=1, description="Latest arrival in minutes: cooking plus travel")]
MinSpice = Annotated[int | None, Field(ge=0, le=5, description="0 is mild. Use 3 for 'spicy'")]
MaxSpice = Annotated[int | None, Field(ge=0, le=5, description="Use 1 or 2 for 'mild' or 'less spicy'")]
IncludeClosed = Annotated[bool, Field(description="Also show closed restaurants, which cannot take orders")]
Limit = Annotated[int, Field(ge=1, le=20, description="How many restaurants to return")]
DishId = Annotated[str, Field(max_length=20, description="Dish id, like D0001")]


class SearchFilters(BaseModel):
    query: Query = None
    cuisine: Cuisine = None
    veg_only: VegOnly = False
    max_price: MaxPrice = None
    min_rating: MinRating = None
    max_eta_minutes: MaxEta = None
    min_spice: MinSpice = None
    max_spice: MaxSpice = None
    include_closed: IncludeClosed = False
    limit: Limit = 8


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
    left_out: list[str] = Field([], description="If nothing was found: why matching dishes are unsafe for this user")
    next_step: str | None = Field(None, description="What to do if nothing was found")


class MenuOut(BaseModel):
    restaurant: RestaurantOut
    dishes: list[MenuDish]


# ---- cart and orders ----


AddQuantity = Annotated[int, Field(ge=1, le=50, description="How many to add to what is already there")]
NewQuantity = Annotated[int, Field(ge=0, le=50, description="The new quantity. 0 removes the dish")]
ReplaceCart = Annotated[
    bool, Field(description="Empty the cart first if it has another restaurant's food. Ask the user before using this")
]


class AddItemIn(BaseModel):
    dish_id: DishId
    quantity: AddQuantity = 1
    replace_cart: ReplaceCart = False


class SetQuantityIn(BaseModel):
    quantity: NewQuantity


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


class UsualDish(BaseModel):
    dish_id: str
    name: str
    restaurant_name: str
    price: int
    times_ordered: int
    usual_quantity: int
    problem: str | None = Field(None, description="Why it cannot be ordered right now, if so")


class UsualOut(BaseModel):
    dishes: list[UsualDish] = Field(description="Most often ordered first. Empty for a new user")
    favourite_cuisine: str | None


# ---- Genie ----


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


class ChatLine(BaseModel):
    role: Literal["user", "assistant"]
    text: str


class HeardOut(BaseModel):
    text: str

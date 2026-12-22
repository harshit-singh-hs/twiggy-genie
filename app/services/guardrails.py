"""Food safety rules. Plain code, so no prompt can talk its way around them."""

ALLERGENS = ("dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut")

# What people say -> what the dataset calls it. "nuts" is unclear, so it blocks both kinds.
ALLERGEN_ALIASES = {
    "nut": ("peanut", "tree_nut"),
    "milk": ("dairy",),
    "lactose": ("dairy",),
    "wheat": ("gluten",),
    "soya": ("soy",),
    "cashew": ("tree_nut",),
    "almond": ("tree_nut",),
    "prawn": ("shellfish",),
    "shrimp": ("shellfish",),
    "crab": ("shellfish",),
}

DIET_ALIASES = {
    "vegetarian": "veg",
    "egg": "eggetarian",
    "non-veg": "nonveg",
    "non_veg": "nonveg",
    "non veg": "nonveg",
    "non-vegetarian": "nonveg",
}
ALLOWED_VEG_TYPES = {
    "veg": {"veg"},
    "jain": {"veg"},
    "eggetarian": {"veg", "egg"},
    "nonveg": {"veg", "egg", "nonveg"},
}


def normalise_diet(value: str) -> str:
    key = value.strip().lower()
    return DIET_ALIASES.get(key, key)


def normalise_allergens(values: list[str]) -> list[str]:
    """Reject anything we have no data for: ignoring it would give false safety."""
    found = set()
    for value in values:
        key = value.strip().lower().replace(" ", "_").replace("-", "_")
        singular = key.removesuffix("s")
        if key in ALLERGENS or singular in ALLERGENS:
            found.add(key if key in ALLERGENS else singular)
        elif singular in ALLERGEN_ALIASES:
            found.update(ALLERGEN_ALIASES[singular])
        else:
            raise ValueError(f"We cannot check for '{value}'. Supported allergens: {', '.join(ALLERGENS)}")
    return sorted(found)


def violations(user, dish) -> list[str]:
    """Every reason this user must not be served this dish. Empty means it is allowed."""
    reasons = [f"contains {a}, which you are allergic to" for a in dish.allergens if a in user.allergens]
    if dish.veg_type not in ALLOWED_VEG_TYPES[user.diet]:
        reasons.append(f"is {dish.veg_type}, but your diet is {user.diet}")
    elif user.diet == "jain" and not dish.jain_friendly:
        reasons.append("is not Jain-friendly")
    return reasons

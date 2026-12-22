"""Create the tables and load the dataset. Safe to run again: python -m app.seed"""

import json
from pathlib import Path

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from app.db import SessionLocal, engine
from app.models import Base, Dish, Restaurant, User
from app.schemas import SignupIn
from app.services import accounts

DATA = Path(__file__).parent.parent / "twiggy_genie_v1"

# Public on purpose: these are the test logins in the README.
DEMO_PASSWORD = "twiggy-demo-123"
DEMO_USERS = [
    {"name": "Asha", "email": "asha@twiggy.test", "diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"},
    {"name": "Jinal", "email": "jinal@twiggy.test", "diet": "jain", "allergens": [], "city": "Mumbai"},
    {"name": "Ravi", "email": "ravi@twiggy.test", "diet": "nonveg", "allergens": ["shellfish"], "city": "Chennai"},
]


def load(name: str) -> list[dict]:
    return json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))


def seed(db: Session) -> None:
    if db.scalar(select(Restaurant.id).limit(1)) is None:
        db.execute(insert(Restaurant), load("restaurants"))
        db.execute(insert(Dish), load("dishes"))
        db.commit()
    for demo in DEMO_USERS:
        if db.scalar(select(User.id).where(User.email == demo["email"])) is None:
            address = f"12 Demo Road, {demo['city']}"
            accounts.signup(db, SignupIn(**demo, address=address, password=DEMO_PASSWORD))


if __name__ == "__main__":
    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        seed(session)
    print("Database is ready.")

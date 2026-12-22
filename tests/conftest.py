import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import get_db, make_engine
from app.main import app
from app.models import Base
from app.seed import seed


@pytest.fixture(scope="session")
def session_factory():
    """In-memory SQLite by default. Set TEST_DATABASE_URL to run the same tests on Postgres."""
    if url := os.getenv("TEST_DATABASE_URL"):
        engine = make_engine(url)
    else:
        engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        # SQLite ignores foreign keys unless asked; Postgres always checks them.
        event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory() as db:
        seed(db)
    return factory


@pytest.fixture
def db(session_factory):
    with session_factory() as session:
        yield session


@pytest.fixture(scope="session")
def client(session_factory):
    def test_db():
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = test_db
    return TestClient(app)


class Api:
    """A logged-in user for tests."""

    def __init__(self, client: TestClient, token: str):
        self.client = client
        self.headers = {"Authorization": f"Bearer {token}"}

    def call(self, method: str, path: str, expect: int = 200, **kwargs):
        response = self.client.request(method, "/api" + path, headers=self.headers, **kwargs)
        assert response.status_code == expect, response.text
        return response.json() if response.content else None

    def error(self, method: str, path: str, expect: int = 409, **kwargs) -> str:
        return self.call(method, path, expect, **kwargs)["error"]["code"]

    def add(self, dish_id: str, quantity: int = 1, **extra):
        return self.call("POST", "/cart/items", json={"dish_id": dish_id, "quantity": quantity, **extra})


@pytest.fixture
def make_user(client):
    def make(diet="nonveg", allergens=(), city="Bengaluru", budget=500) -> Api:
        profile = {"diet": diet, "allergens": list(allergens), "city": city, "budget": budget}
        response = client.post("/api/eval/token", json=profile)
        assert response.status_code == 200, response.text
        return Api(client, response.json()["token"])

    return make

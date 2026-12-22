from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings


def make_engine(url: str):
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})

    # Neon gives a postgres:// URL; SQLAlchemy needs the driver name in it.
    url = "postgresql+psycopg://" + url.split("://", 1)[1]
    # pre_ping replaces connections that died while Neon was asleep.
    # prepare_threshold=None because Neon's pooler shares connections between clients.
    return create_engine(
        url, pool_size=3, max_overflow=5, pool_pre_ping=True, connect_args={"prepare_threshold": None}
    )


engine = make_engine(settings.database_url)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """One database session per request."""
    with SessionLocal() as db:
        yield db

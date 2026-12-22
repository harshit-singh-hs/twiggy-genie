from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.db import get_db
from app.errors import DomainError
from app.models import User
from app.services import accounts

DB = Annotated[Session, Depends(get_db)]
Bearer = Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]


def current_user(db: DB, bearer: Bearer) -> User:
    user = accounts.user_from_token(db, bearer.credentials) if bearer else None
    if user is None:
        raise DomainError("NOT_LOGGED_IN", "Log in first, then send your bearer token.", 401)
    return user


CurrentUser = Annotated[User, Depends(current_user)]

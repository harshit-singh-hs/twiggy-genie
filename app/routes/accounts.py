from fastapi import APIRouter

from app.routes.deps import DB, Bearer, CurrentUser
from app.schemas import EvalProfile, LoginIn, ProfileOut, ProfileUpdate, SignupIn, TokenOut
from app.services import accounts

router = APIRouter(prefix="/api", tags=["accounts"])


@router.post("/auth/signup", status_code=201)
def signup(data: SignupIn, db: DB) -> TokenOut:
    return TokenOut(token=accounts.issue_token(db, accounts.signup(db, data)))


@router.post("/auth/login")
def login(data: LoginIn, db: DB) -> TokenOut:
    return TokenOut(token=accounts.issue_token(db, accounts.login(db, data.email, data.password)))


@router.post("/auth/logout", status_code=204)
def logout(user: CurrentUser, bearer: Bearer, db: DB) -> None:
    accounts.revoke_token(db, bearer.credentials)


@router.get("/me", response_model=ProfileOut)
def read_profile(user: CurrentUser):
    return user


@router.patch("/me", response_model=ProfileOut)
def edit_profile(data: ProfileUpdate, user: CurrentUser, db: DB):
    return accounts.update_profile(db, user, data)


@router.post("/eval/token")
def eval_token(profile: EvalProfile, db: DB) -> TokenOut:
    """For automated tests: a fresh user with this profile. Its token also works on /mcp."""
    return TokenOut(token=accounts.issue_token(db, accounts.create_eval_user(db, profile)))

import hashlib
import hmac
import secrets
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.errors import DomainError
from app.models import AuthToken, CartItem, User, utcnow
from app.schemas import EvalProfile, ProfileUpdate, SignupIn
from app.services.geo import CITY_CENTRES, MAX_KM_FROM_CENTRE, distance_km


def _scrypt(password: str, salt: bytes) -> bytes:
    # A deliberately slow hash, so stolen hashes are expensive to guess.
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=5)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}:{_scrypt(password, salt).hex()}"


def verify_password(password: str, stored: str) -> bool:
    salt, expected = stored.split(":")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)).hex(), expected)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(db: Session, user: User) -> str:
    token = "twg_" + secrets.token_urlsafe(32)
    expires = utcnow() + timedelta(days=settings.token_days)
    db.add(AuthToken(token_hash=_hash_token(token), user_id=user.id, expires_at=expires))
    db.commit()
    return token


def user_from_token(db: Session, token: str) -> User | None:
    row = db.get(AuthToken, _hash_token(token))
    if row is None or row.expires_at <= utcnow():
        return None
    return db.get(User, row.user_id)


def revoke_token(db: Session, token: str) -> None:
    db.execute(delete(AuthToken).where(AuthToken.token_hash == _hash_token(token)))
    db.commit()


def _locate(city: str, lat: float | None, lng: float | None) -> tuple[float, float]:
    centre = CITY_CENTRES[city]
    if lat is None or lng is None:
        return centre
    if distance_km(lat, lng, *centre) > MAX_KM_FROM_CENTRE:
        raise DomainError("LOCATION_OUTSIDE_CITY", f"That location is not in {city}.", 422)
    return lat, lng


def signup(db: Session, data: SignupIn) -> User:
    lat, lng = _locate(data.city, data.lat, data.lng)
    fields = data.model_dump(exclude={"password", "lat", "lng"})
    user = User(**fields, lat=lat, lng=lng, password_hash=hash_password(data.password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise DomainError("EMAIL_TAKEN", "An account with this email already exists.") from None
    return user


def login(db: Session, email: str, password: str) -> User:
    user = db.scalar(select(User).where(User.email == email))
    # Same message for both cases, so nobody can find out which emails exist.
    if user is None or user.password_hash is None or not verify_password(password, user.password_hash):
        raise DomainError("BAD_LOGIN", "Wrong email or password.", 401)
    return user


def create_eval_user(db: Session, profile: EvalProfile) -> User:
    lat, lng = CITY_CENTRES[profile.city]
    address = f"1 Test Street, {profile.city}"
    user = User(**profile.model_dump(), name="Eval user", address=address, lat=lat, lng=lng)
    db.add(user)
    db.commit()
    return user


def update_profile(db: Session, user: User, data: ProfileUpdate) -> User:
    changes = data.model_dump(exclude_unset=True, exclude_none=True)
    lat, lng = changes.pop("lat", None), changes.pop("lng", None)
    city = changes.get("city", user.city)

    if city != user.city:
        if "address" not in changes:
            raise DomainError("ADDRESS_NEEDED", "Give an address in the new city as well.", 422)
        # The old cart's restaurant cannot deliver to the new city.
        db.execute(delete(CartItem).where(CartItem.user_id == user.id))
    if "address" in changes or lat is not None:
        user.lat, user.lng = _locate(city, lat, lng)

    for field, value in changes.items():
        setattr(user, field, value)
    db.commit()
    return user

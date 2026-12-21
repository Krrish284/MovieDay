from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..database import SessionLocal, session_scope
from ..models import User
from ..ratelimit import rate_limit
from ..schemas import LoginIn, RegisterIn
from ..security import create_token, current_user, hash_password, public_user, verify_password
from ..services.errors import AppError

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", dependencies=[Depends(rate_limit("register", 10, 60))])
def register(body: RegisterIn):
    try:
        with session_scope() as s:
            user = User(
                name=body.name.strip(),
                email=body.email.lower(),
                phone=body.phone,
                password_hash=hash_password(body.password),
                role="customer",  # only customers can self-register; staff accounts are created by an admin
            )
            s.add(user)
            s.flush()
            return {"token": create_token(user), "user": public_user(user)}
    except IntegrityError:
        raise AppError("EMAIL_TAKEN", "An account with this email already exists.", 409)


@router.post("/login", dependencies=[Depends(rate_limit("login", 20, 60))])
def login(body: LoginIn):
    with SessionLocal() as s:
        user = s.scalar(select(User).where(User.email == body.email.lower()))
    # Same message for "no such user" and "wrong password" so accounts cannot be enumerated.
    if user is None or not verify_password(body.password, user.password_hash):
        raise AppError("BAD_CREDENTIALS", "Incorrect email or password.", 401)
    return {"token": create_token(user), "user": public_user(user)}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return public_user(user)

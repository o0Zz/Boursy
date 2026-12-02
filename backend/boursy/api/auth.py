"""Login with a username and password, a signed session cookie, and user management for admins."""

import hmac
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from boursy.db.models import User
from boursy.db.session import get_db
from boursy.timeutil import to_iso_utc
from boursy.users import (
    UserError,
    admin_count,
    check_new_password,
    check_password,
    create_user,
    delete_user,
    get_by_name,
    set_password,
    setup_admin,
    setup_pending,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])

FAILED_LOGIN_DELAY_S = 1.0


def require_user(request: Request) -> int:
    """Router guard: the id of the logged-in user (the cookie is signed, so it cannot be forged)."""
    user_id = request.session.get("user_id")
    if not isinstance(user_id, int):
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user_id


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = db.get(User, require_user(request))
    key = request.session.get("key")
    # Deleted, or password changed since this session started.
    if user is None or not isinstance(key, str) or not hmac.compare_digest(key, user.session_key):
        request.session.clear()
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admins only")
    return user


def user_out(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "is_admin": user.is_admin,
        "created_at": to_iso_utc(user.created_at),
    }


class LoginIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)) -> dict:
    user = get_by_name(db, body.username)
    if user is None or not check_password(body.password, user.password_hash):
        time.sleep(FAILED_LOGIN_DELAY_S)  # slow down guessing
        raise HTTPException(status_code=401, detail="Wrong username or password")
    return start_session(request, user)


def start_session(request: Request, user: User) -> dict:
    request.session.clear()
    request.session["user_id"] = user.id
    request.session["key"] = user.session_key
    return user_out(user)


@router.get("/setup")
def setup_status(db: Session = Depends(get_db)) -> dict:
    """True on a new install: the login page then creates the admin account."""
    return {"needed": setup_pending(db) is not None}


@router.post("/setup")
def setup(body: LoginIn, request: Request, db: Session = Depends(get_db)) -> dict:
    try:
        user = setup_admin(db, body.username, body.password)
    except UserError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return start_session(request, user)


@router.post("/logout")
def logout(request: Request) -> dict:
    request.session.clear()
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(current_user)) -> dict:
    return user_out(user)


class PasswordIn(BaseModel):
    current: str = Field(max_length=256)
    new: str = Field(max_length=256)


@router.post("/password")
def change_password(
    body: PasswordIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> dict:
    if not check_password(body.current, user.password_hash):
        time.sleep(FAILED_LOGIN_DELAY_S)
        raise HTTPException(status_code=403, detail="Wrong current password")
    try:
        check_new_password(body.new)
    except UserError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    set_password(user, body.new)  # ends the user's other sessions
    db.commit()
    request.session["key"] = user.session_key  # but keeps this one
    return {"ok": True}


# ---------------------------------------------------------------- user management (admins)

users = APIRouter(prefix="/api/users", tags=["auth"], dependencies=[Depends(require_admin)])


@users.get("")
def list_users(db: Session = Depends(get_db)) -> list[dict]:
    return [user_out(u) for u in db.scalars(select(User).order_by(User.id))]


class UserIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    is_admin: bool = False


@users.post("", status_code=201)
def add_user(body: UserIn, db: Session = Depends(get_db)) -> dict:
    try:
        return user_out(create_user(db, body.username, body.password, body.is_admin))
    except UserError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class UserPatch(BaseModel):
    password: str | None = Field(None, max_length=256)
    is_admin: bool | None = None


def user_or_404(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="No such user")
    return user


@users.patch("/{user_id}")
def update_user(user_id: int, body: UserPatch, db: Session = Depends(get_db)) -> dict:
    user = user_or_404(db, user_id)
    try:
        if body.password is not None:
            check_new_password(body.password)
            set_password(user, body.password)
        if body.is_admin is not None and body.is_admin != user.is_admin:
            if not body.is_admin and admin_count(db) <= 1:
                raise UserError("Cannot remove the last admin")
            user.is_admin = body.is_admin
    except UserError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    db.commit()
    return user_out(user)


@users.delete("/{user_id}")
def remove_user(user_id: int, admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    user = user_or_404(db, user_id)
    if user.id == admin.id:
        raise HTTPException(status_code=422, detail="You cannot delete your own account")
    try:
        delete_user(db, user)
    except UserError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"ok": True}

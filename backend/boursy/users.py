"""User accounts: password hashing, first admin, deletion."""

import base64
import hashlib
import hmac
import logging
import re
import secrets

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from boursy.db.models import AppConfig, BacktestRun, Notification, Portfolio, User, new_session_key
from boursy.trading.portfolio import delete_portfolio

log = logging.getLogger(__name__)

# scrypt cost: about 50 ms and 16 MB per hash.
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**14, 8, 1
USERNAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{1,31}")
MIN_PASSWORD = 8


class UserError(ValueError):
    pass


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
    b64 = base64.b64encode
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${b64(salt).decode()}${b64(digest).decode()}"


def check_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, digest = stored.split("$")
    except ValueError:
        return False
    if algo != "scrypt":
        return False
    expected = base64.b64decode(digest)
    actual = hashlib.scrypt(
        password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=len(expected)
    )
    return hmac.compare_digest(actual, expected)


def set_password(user: User, password: str) -> None:
    """Store the new hash and end every open session of the user."""
    user.password_hash = hash_password(password)
    user.session_key = new_session_key()


def check_new_password(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise UserError(f"The password needs at least {MIN_PASSWORD} characters")


def normalize_username(username: str) -> str:
    name = username.strip().lower()
    if not USERNAME_RE.fullmatch(name):
        raise UserError("Username: 2 to 32 characters, letters, digits, dot, dash or underscore")
    return name


def get_by_name(session: Session, username: str) -> User | None:
    return session.scalar(select(User).where(User.username == username.strip().lower()))


def create_user(session: Session, username: str, password: str, is_admin: bool = False) -> User:
    name = normalize_username(username)
    check_new_password(password)
    if get_by_name(session, name):
        raise UserError(f"User {name} already exists")
    user = User(username=name, password_hash=hash_password(password), is_admin=is_admin)
    session.add(user)
    session.commit()
    return user


def admin_count(session: Session) -> int:
    return session.scalar(select(func.count(User.id)).where(User.is_admin.is_(True))) or 0


def delete_user(session: Session, user: User) -> None:
    """Delete the user with their portfolios, settings, backtests and notifications."""
    if user.is_admin and admin_count(session) <= 1:
        raise UserError("Cannot delete the last admin")
    for pf in session.scalars(select(Portfolio).where(Portfolio.user_id == user.id)).all():
        delete_portfolio(session, pf)
    for model in (AppConfig, BacktestRun, Notification):
        session.execute(delete(model).where(model.user_id == user.id))
    session.delete(user)
    session.commit()


DEFAULT_ADMIN = "admin"


def first_admin(session: Session) -> User | None:
    return session.scalar(select(User).where(User.is_admin.is_(True)).order_by(User.id).limit(1))


def setup_pending(session: Session) -> User | None:
    """The admin to set up, while no user has a password yet (a new install)."""
    if session.scalar(select(User.id).where(User.password_hash != "").limit(1)) is not None:
        return None
    return first_admin(session)


def setup_admin(session: Session, username: str, password: str) -> User:
    """First start: give the admin its name and password, chosen on the login page."""
    admin = setup_pending(session)
    if admin is None:
        raise UserError("Boursy is already set up: sign in")
    name = normalize_username(username)
    check_new_password(password)
    other = get_by_name(session, name)
    if other is not None and other.id != admin.id:
        raise UserError(f"User {name} already exists")
    admin.username = name
    set_password(admin, password)
    session.commit()
    log.info("Admin account %r set up", name)
    return admin


def bootstrap(session: Session) -> None:
    """Make sure an admin exists. Until a user has a password, the login page sets that admin up."""
    if first_admin(session) is None:
        session.add(User(username=DEFAULT_ADMIN, password_hash="", is_admin=True))
        session.commit()
    if setup_pending(session) is not None:
        log.warning("No account has a password yet: open Boursy to create the admin account")

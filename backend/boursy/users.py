"""User accounts: password hashing, first admin, deletion."""

import base64
import hashlib
import hmac
import logging
import re
import secrets

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from boursy.appconfig import load_app_settings, save_app_settings
from boursy.config import Settings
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


def bootstrap(session: Session, settings: Settings) -> None:
    """Make sure a first admin exists and can log in with BOURSY_APP_PASSWORD.

    The password from the environment is used only while the admin has none: once set (or changed in
    the dashboard), the hash in the database wins. The first time, the admin also takes the ntfy topic
    and email address of the environment, which used to be global.
    """
    admin = session.scalar(select(User).where(User.is_admin.is_(True)).order_by(User.id).limit(1))
    if admin is None:
        admin = User(username="owner", password_hash="", is_admin=True)
        session.add(admin)
        session.commit()
        log.info("Created the first admin user 'owner'")
    if admin.password_hash or not settings.app_password:
        return
    set_password(admin, settings.app_password)
    cfg = load_app_settings(session, admin.id)
    cfg.notify.ntfy_topic = cfg.notify.ntfy_topic or settings.ntfy_topic
    cfg.notify.mail_to = cfg.notify.mail_to or settings.mail_to
    save_app_settings(session, admin.id, cfg)
    log.info("Password of admin %r set from BOURSY_APP_PASSWORD", admin.username)

"""Password hashing, JWTs and the session cookie (design 6.3; v0.2 design 6.2).

Token kinds, all bound to the user's token_version so revocation is immediate:
- session: console cookie (or Bearer), 60 min, renewed while in use.
- channel: bot Bearer token (claim ch="wa"), CHANNEL_TOKEN_MINUTES, never renewed.
- reset / console_setup: one-time links, 30 min (purpose claim).
"""

import time

import jwt
from fastapi import Response
from fastapi.exceptions import RequestValidationError
from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError

from src.config import settings

ALGORITHM = "HS256"
COOKIE = "session"
RENEW_BELOW_SECONDS = 30 * 60
RESET_MINUTES = 30
CONSOLE_SETUP_MINUTES = 30
CHANNEL_WHATSAPP = "wa"

_hasher = PasswordHash.recommended()  # Argon2id
# Verified against when the email is unknown, so timing doesn't reveal accounts.
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, hashed: str | None) -> tuple[bool, str | None]:
    """(ok, new_hash): new_hash is set when the stored hash needs upgrading."""
    try:
        return _hasher.verify_and_update(password, hashed or _DUMMY_HASH)
    except UnknownHashError:
        return False, None


def invalid(field: str, message: str) -> RequestValidationError:
    """A 422 with `fields` populated, for checks Pydantic can't do alone."""
    return RequestValidationError(
        [{"loc": ("body", field), "msg": message, "type": "value_error"}]
    )


def check_password_not_email(password: str, email: str | None, field: str = "password"):
    if email and password.lower() == email.lower():
        raise invalid(field, "Password must not be the same as your email.")


def _encode(claims: dict, minutes: int) -> str:
    now = int(time.time())
    return jwt.encode(
        {"iat": now, "exp": now + minutes * 60, **claims},
        settings.jwt_secret,
        algorithm=ALGORITHM,
    )


def session_token(user, auth_time: int | None = None) -> str:
    return _encode(
        {
            "sub": str(user.id),
            "ver": user.token_version,
            "auth_time": auth_time or int(time.time()),
        },
        settings.access_token_minutes,
    )


def reset_token(user) -> str:
    return _encode(
        {"sub": str(user.id), "ver": user.token_version, "purpose": "reset"},
        RESET_MINUTES,
    )


def channel_token(user) -> str:
    """Short-lived token the bot uses to act as this user (v0.2 design 6.2)."""
    return _encode(
        {"sub": str(user.id), "ver": user.token_version, "ch": CHANNEL_WHATSAPP},
        settings.channel_token_minutes,
    )


def console_setup_token(user) -> str:
    return _encode(
        {"sub": str(user.id), "ver": user.token_version, "purpose": "console_setup"},
        CONSOLE_SETUP_MINUTES,
    )


def decode(token: str, purpose: str | None = None) -> dict:
    """Raises jwt.InvalidTokenError on a bad signature, expiry, or wrong purpose."""
    claims = jwt.decode(
        token,
        settings.jwt_secret,
        algorithms=[ALGORITHM],
        options={"require": ["sub", "ver", "iat", "exp"]},
    )
    # A reset token must never work as a session, and vice versa.
    if claims.get("purpose") != purpose:
        raise jwt.InvalidTokenError("wrong token purpose")
    return claims


def set_session_cookie(response: Response, user, auth_time: int | None = None):
    set_token_cookie(response, session_token(user, auth_time))


def set_token_cookie(response: Response, token: str):
    response.set_cookie(
        COOKIE,
        token,
        max_age=settings.access_token_minutes * 60,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.is_prod,
    )


def clear_session_cookie(response: Response):
    response.delete_cookie(
        COOKIE, path="/", httponly=True, samesite="lax", secure=settings.is_prod
    )

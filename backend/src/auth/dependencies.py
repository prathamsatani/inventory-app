import time
from collections.abc import Generator

import jwt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from src.auth import security
from src.auth.models import User
from src.auth.permissions import has_permission
from src.config import settings
from src.database import SessionLocal


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Session from the `session` cookie or `Authorization: Bearer` (design 6.3).

    Rejects expired tokens, revoked ones (ver != token_version) and inactive users.
    Re-issues the cookie when < 30 min remain, until auth_time is SESSION_MAX_DAYS old.
    Bot tokens (claim ch) are accepted only as Bearer and are never renewed.
    """
    creds_error = HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "Not signed in or session expired.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    token = request.cookies.get(security.COOKIE)
    from_cookie = token is not None
    auth = request.headers.get("Authorization", "")
    if not token and auth[:7].lower() == "bearer ":
        token = auth[7:]
    if not token:
        raise creds_error
    try:
        claims = security.decode(token)
        user = db.get(User, int(claims["sub"]))
    except (jwt.InvalidTokenError, ValueError):
        raise creds_error from None
    if user is None or not user.is_active or claims["ver"] != user.token_version:
        raise creds_error
    if "ch" in claims:
        # A bot token never becomes a browser cookie and is never renewed.
        if from_cookie or claims["ch"] != security.CHANNEL_WHATSAPP:
            raise creds_error
        request.state.user_id = user.id
        request.state.channel = "bot"
        return user

    request.state.user_id = user.id  # for the access log
    request.state.channel = "console"
    now = int(time.time())
    auth_time = claims.get("auth_time", claims["iat"])
    if (
        claims["exp"] - now < security.RENEW_BELOW_SECONDS
        and now - auth_time < settings.session_max_days * 86400
    ):
        # Applied to the final response by main.request_context, so renewal also
        # survives routes that return their own Response (304s, CSV downloads).
        request.state.renewed_token = security.session_token(user, auth_time)
    return user


def require(permission: str):
    """Route guard: 403 unless the actor has `permission` after hierarchy + overrides.

    Usage: @router.delete(..., dependencies=[Depends(require("item:delete"))])
    """

    def dep(user: User = Depends(current_user)) -> User:
        if not has_permission(user, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing permission: {permission}",
            )
        return user

    return dep

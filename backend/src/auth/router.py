import logging
import math
import smtplib
from datetime import timedelta
from email.message import EmailMessage

import jwt
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    Response,
)
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.audit import service as audit
from src.audit.models import AuditLog
from src.auth import security
from src.auth.dependencies import current_user, get_db
from src.auth.models import User
from src.auth.permissions import has_console_access
from src.auth.schemas import (
    ConsoleSetupConfirm,
    ConsoleSetupLink,
    Login,
    ResetConfirm,
    ResetRequest,
)
from src.config import settings
from src.users.schemas import Me, me

router = APIRouter(prefix="/auth", tags=["auth"])
log = logging.getLogger("api.auth")

FAILED_LOGIN_LIMIT = 5
FAILED_LOGIN_WINDOW = timedelta(minutes=15)


def _user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(func.lower(User.email) == email.lower()))


def _email_taken() -> HTTPException:
    return HTTPException(
        409, {"code": "email_taken", "message": "That email is already registered."}
    )


def _no_console_access() -> HTTPException:
    return HTTPException(
        403,
        {
            "code": "no_console_access",
            "message": "The console is for Admins. Please use the WhatsApp bot.",
        },
    )


def _check_rate_limit(db: Session, email: str, ip: str | None) -> None:
    """NFR-SEC-5: 429 once 5 failures in 15 min match this email or client IP.

    The IP is request.client.host. Behind Caddy and the Next.js rewrite every request
    arrives from a proxy, so uvicorn must run with `--proxy-headers
    --forwarded-allow-ips=<proxy IPs>`, or all clients share one IP (and one limit).
    """
    match = AuditLog.after["email"].astext == email
    if ip:
        match = or_(match, func.host(AuditLog.ip) == ip)
    # When the 5th most recent matching failure ages out, the count drops below 5.
    remaining = db.scalar(
        select(AuditLog.created_at + FAILED_LOGIN_WINDOW - func.now())
        .where(
            AuditLog.action == "auth.login_failed",
            AuditLog.created_at > func.now() - FAILED_LOGIN_WINDOW,
            match,
        )
        .order_by(AuditLog.created_at.desc())
        .offset(FAILED_LOGIN_LIMIT - 1)
        .limit(1)
    )
    if remaining is not None:
        raise HTTPException(
            429,
            {"code": "rate_limited", "message": "Too many failed logins. Try later."},
            headers={"Retry-After": str(max(1, math.ceil(remaining.total_seconds())))},
        )


@router.post("/login", response_model=Me)
def login(
    body: Login, request: Request, response: Response, db: Session = Depends(get_db)
):
    request.state.channel = "console"
    email = body.email.strip().lower()
    _check_rate_limit(db, email, request.client.host if request.client else None)
    user = _user_by_email(db, email)
    ok, new_hash = security.verify_password(
        body.password, user.hashed_password if user else None
    )
    if not (user and ok and user.is_active):
        audit.log(
            db, None, "auth.login_failed", after={"email": email}, request=request
        )
        db.commit()
        raise HTTPException(
            401, {"code": "invalid_credentials", "message": "Wrong email or password."}
        )
    if not has_console_access(db, user):
        # Right password, wrong place: not a failed login (FR-AUTH-3).
        raise _no_console_access()
    if new_hash:
        user.hashed_password = new_hash
    audit.log(db, user.id, "auth.login", "user", user.id, request=request)
    db.commit()
    security.set_session_cookie(response, user)
    return me(user)


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    user.token_version += 1  # revokes every session of this user
    audit.log(db, user.id, "auth.logout", "user", user.id, request=request)
    db.commit()
    security.clear_session_cookie(response)


def _send_reset_email(email: str, link: str) -> None:
    if not settings.smtp_host:
        if settings.is_prod:  # never write live reset links into production logs
            log.warning("SMTP_HOST not set; password reset email not sent")
        else:
            print(f"Password reset link for {email}: {link}", flush=True)
        return
    msg = EmailMessage()
    msg["Subject"] = "Reset your password"
    msg["From"] = settings.mail_from or settings.smtp_user or "noreply@localhost"
    msg["To"] = email
    msg.set_content(
        f"Use this link within {security.RESET_MINUTES} minutes to set a new "
        f"password:\n\n{link}\n\nIf you didn't ask for this, ignore this email."
    )
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
            if settings.smtp_user:
                smtp.starttls()
                smtp.login(settings.smtp_user, settings.smtp_password or "")
            smtp.send_message(msg)
    except (OSError, smtplib.SMTPException):
        log.exception("password reset email failed")


@router.post("/password-reset/request", status_code=202)
def reset_request(
    body: ResetRequest, tasks: BackgroundTasks, db: Session = Depends(get_db)
):
    # Same response whether or not the account exists (no enumeration); the email is
    # sent after the response so timing doesn't leak it either.
    user = _user_by_email(db, body.email.strip())
    if user and user.is_active and user.hashed_password:
        link = (
            f"{settings.frontend_url}/reset-password?token={security.reset_token(user)}"
        )
        tasks.add_task(_send_reset_email, user.email, link)
    return {"status": "accepted"}


@router.post("/password-reset/confirm", status_code=204)
def reset_confirm(body: ResetConfirm, request: Request, db: Session = Depends(get_db)):
    try:
        claims = security.decode(body.token, purpose="reset")
        # Locked so two concurrent uses of one link can't both pass the ver check.
        user = db.get(User, int(claims["sub"]), with_for_update=True)
    except (jwt.InvalidTokenError, ValueError):
        user = None
    if not user or not user.is_active or claims["ver"] != user.token_version:
        raise HTTPException(
            400,
            {
                "code": "invalid_token",
                "message": "This reset link is invalid or has expired.",
            },
        )
    security.check_password_not_email(body.password, user.email)
    user.hashed_password = security.hash_password(body.password)
    user.token_version += 1  # single-use link; ends every existing session
    audit.log(db, user.id, "auth.password_reset", "user", user.id, request=request)
    db.commit()


# --- Console setup (FR-AUTH-9): Admins joined on WhatsApp get console sign-in details
# through a one-time link the bot sends them.


@router.post("/console-setup/link", response_model=ConsoleSetupLink)
def console_setup_link(
    user: User = Depends(current_user), db: Session = Depends(get_db)
):
    if not has_console_access(db, user):
        raise _no_console_access()
    token = security.console_setup_token(user)
    return ConsoleSetupLink(
        url=f"{settings.console_url}/console-setup?token={token}",
        expires_in_minutes=security.CONSOLE_SETUP_MINUTES,
    )


@router.post("/console-setup/confirm", response_model=Me)
def console_setup_confirm(
    body: ConsoleSetupConfirm,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    request.state.channel = "console"
    try:
        claims = security.decode(body.token, purpose="console_setup")
        user = db.get(User, int(claims["sub"]), with_for_update=True)
    except (jwt.InvalidTokenError, ValueError):
        user = None
    if not user or not user.is_active or claims["ver"] != user.token_version:
        raise HTTPException(
            400,
            {
                "code": "invalid_token",
                "message": "This link is invalid or has expired. Ask the bot for a new one.",
            },
        )
    if not has_console_access(db, user):
        raise _no_console_access()
    email = body.email.lower()
    taken = db.scalar(
        select(User.id).where(func.lower(User.email) == email, User.id != user.id)
    )
    if taken:
        raise _email_taken()
    before = {"email": user.email, "had_password": user.hashed_password is not None}
    user.email = email
    user.hashed_password = security.hash_password(body.password)
    user.token_version += 1  # single-use link; ends other sessions and bot tokens
    try:
        with db.begin_nested():  # the pre-check races with uq_users_email_lower
            db.flush()
    except IntegrityError:
        raise _email_taken() from None
    audit.log(
        db,
        user.id,
        "auth.console_setup",
        "user",
        user.id,
        before,
        {"email": email},
        request,
    )
    db.commit()
    security.set_session_cookie(response, user)
    return me(user)

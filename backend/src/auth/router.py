import logging
import smtplib
from datetime import timedelta
from email.message import EmailMessage

import jwt
from botocore.exceptions import ClientError
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    Response,
)

from src.audit import service as audit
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
from src.db import APP_TABLE, Session, UniqueViolation, client, now
from src.users.schemas import Me, me

router = APIRouter(prefix="/auth", tags=["auth"])
log = logging.getLogger("api.auth")

FAILED_LOGIN_LIMIT = 5
FAILED_LOGIN_WINDOW = timedelta(minutes=15)


def _user_by_email(db: Session, email: str) -> User | None:
    email = email.lower()
    return next((u for u in db.all(User) if u.email and u.email.lower() == email), None)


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


def _reserve(*subjects: str) -> list[dict]:
    """NFR-SEC-5: take one attempt per subject ("EMAIL#a@b.c", "IP#1.2.3.4") in the
    current 15-minute window before any password is checked, with a conditional ADD so
    concurrent requests are counted one by one. 429 once a subject has 5 in this window
    and the one before it together (a two-bucket sliding window); give successful
    attempts back with _release. Returns the counter keys.

    The IP is request.client.host (see main.client_ip for how it is trusted).
    """
    t = int(now().timestamp())
    window = int(FAILED_LOGIN_WINDOW.total_seconds())
    end = (t // window + 1) * window
    limited = HTTPException(
        429,
        {"code": "rate_limited", "message": "Too many attempts. Try later."},
        headers={"Retry-After": str(max(1, end - t))},
    )
    keys = []
    for subject in subjects:
        pk = {"S": f"RATE#{subject}"}
        prev = client().get_item(
            TableName=APP_TABLE,
            Key={"pk": pk, "sk": {"S": str(t // window - 1)}},
            ConsistentRead=True,
        )
        left = FAILED_LOGIN_LIMIT - int(prev.get("Item", {}).get("n", {"N": "0"})["N"])
        key = {"pk": pk, "sk": {"S": str(t // window)}}
        ok = left > 0
        if ok:
            try:
                client().update_item(
                    TableName=APP_TABLE,
                    Key=key,
                    UpdateExpression="ADD n :one SET expires_at = :exp",
                    ConditionExpression="attribute_not_exists(n) OR n < :lim",
                    ExpressionAttributeValues={
                        ":one": {"N": "1"},
                        ":lim": {"N": str(left)},
                        ":exp": {"N": str(end + window)},  # still the previous then
                    },
                )
            except ClientError as e:
                if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
                ok = False
        if not ok:
            _release(keys)
            raise limited
        keys.append(key)
    return keys


def _release(keys: list[dict]) -> None:
    for key in keys:
        client().update_item(
            TableName=APP_TABLE,
            Key=key,
            UpdateExpression="ADD n :minus",
            ExpressionAttributeValues={":minus": {"N": "-1"}},
        )


@router.post("/login", response_model=Me)
def login(
    body: Login, request: Request, response: Response, db: Session = Depends(get_db)
):
    request.state.channel = "console"
    email = body.email.strip().lower()
    ip = request.client.host if request.client else None
    attempts = _reserve(f"EMAIL#{email}", *([f"IP#{ip}"] if ip else []))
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
    _release(attempts)  # only failed attempts count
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
    # sent after the response so timing doesn't leak it either. Past the limit per
    # email (existing or not) nothing is sent, with the same answer.
    email = body.email.strip().lower()
    try:
        _reserve(f"RESET#{email}")
    except HTTPException:
        return {"status": "accepted"}
    user = _user_by_email(db, email)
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
        # Two concurrent uses of one link: the second commit fails on _v (409).
        user = db.get(User, int(claims["sub"]))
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
        user = db.get(User, int(claims["sub"]))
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
    taken = _user_by_email(db, email)
    if taken and taken.id != user.id:
        raise _email_taken()
    before = {"email": user.email, "had_password": user.hashed_password is not None}
    user.email = email
    user.hashed_password = security.hash_password(body.password)
    user.token_version += 1  # single-use link; ends other sessions and bot tokens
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
    try:
        db.commit()
    except UniqueViolation:  # the pre-check races with uq_users_email_lower
        raise _email_taken() from None
    security.set_session_cookie(response, user)
    return me(user)

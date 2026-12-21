"""Profile self-service, user administration, join approval and RBAC
(FR-AUTH-4, FR-ADM-1..9, FR-ONB-4..8, FR-NOT-8)."""

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from src.audit import service as audit
from src.auth import security
from src.auth.dependencies import current_user, get_db, require
from src.auth.models import AccountStatus, Permission, Role, User
from src.auth.permissions import has_permission
from src.db import Conflict, Session, now
from src.notifications.models import Notification
from src.notifications.service import notify
from src.products.ownership import release_if_not_owner
from src.schemas import Page, user_ref
from src.users.schemas import (
    AdminUserUpdate,
    JoinRequest,
    Me,
    OverrideSet,
    PasswordChange,
    PermissionOut,
    Preferences,
    ProfileUpdate,
    RoleAssign,
    RoleCreate,
    RoleOut,
    RoleUpdate,
    UserAdmin,
    UserDetail,
    detail,
    me,
    role_out,
)

router = APIRouter(tags=["users"])
manage_users = require("user:manage")
manage_rbac = require("rbac:manage")
approve_users = require("user:approve")


def _get_user(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "User not found.")
    return user


def _not_self(actor: User, user_id: int) -> None:
    if actor.id == user_id:
        raise HTTPException(
            403,
            {
                "code": "cannot_modify_self",
                "message": "Ask another administrator to change your own access.",
            },
        )


def _lock_active_users(db: Session) -> list[User]:
    """Optimistically lock every active user: the commit fails (409 conflict) if any
    of them changed meanwhile, and two RBAC writes can never both commit.

    Call before any change that can remove rbac:manage, then _keep_a_superadmin().
    ponytail: one lock per active user in one transaction (limit 100 writes); fine
    for a household, narrow to rbac:manage holders if it ever grows.
    """
    active = [u for u in db.all(User) if u.is_active]
    for u in active:
        db.lock(u)
    return active


def _keep_a_superadmin(active: list[User]) -> None:
    """FR-ADM-5: checks the in-memory (pending) state of the locked users."""
    if not any(u.is_active and has_permission(u, "rbac:manage") for u in active):
        raise HTTPException(
            409,
            {
                "code": "last_superadmin",
                "message": "At least one active user must keep rbac:manage.",
            },
        )


def _update_profile(
    db: Session, actor: User, user: User, body: ProfileUpdate, request: Request
) -> None:
    changes = body.model_dump(exclude_unset=True)
    if "email" in changes:
        changes["email"] = changes["email"].lower()
        taken = any(
            u.email and u.email.lower() == changes["email"] and u.id != user.id
            for u in db.all(User)
        )
        if taken:
            raise HTTPException(
                409,
                {"code": "email_taken", "message": "That email is already registered."},
            )
    if "phone_number" in changes:
        taken = any(
            u.phone_number == changes["phone_number"] and u.id != user.id
            for u in db.all(User)
        )
        if taken:
            raise HTTPException(
                409,
                {
                    "code": "phone_taken",
                    "message": "That number already has an account.",
                },
            )
    changes = {k: v for k, v in changes.items() if getattr(user, k) != v}
    phone = changes.pop("phone_number", None)
    if phone is not None:  # FR-ADM-9: its own audit action
        audit.log(
            db,
            actor.id,
            "user.phone_changed",
            "user",
            user.id,
            {"phone_number": user.phone_number},
            {"phone_number": phone},
            request,
        )
        user.phone_number = phone
    if not changes:
        return
    before = {k: getattr(user, k) for k in changes}
    for k, v in changes.items():
        setattr(user, k, v)
    audit.log(db, actor.id, "user.updated", "user", user.id, before, changes, request)


# --- Self-service. Declared before /users/{user_id} so "me" isn't parsed as an id.


@router.get("/users/me", response_model=Me)
def get_me(user: User = Depends(current_user)):
    return me(user)


@router.patch("/users/me", response_model=Me)
def update_me(
    body: ProfileUpdate,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _update_profile(db, user, user, body, request)
    db.commit()
    return me(user)


@router.post("/users/me/password", status_code=204)
def change_password(
    body: PasswordChange,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if not security.verify_password(body.current_password, user.hashed_password)[0]:
        # 422, not 401: a 401 would send the frontend to the login page.
        raise security.invalid("current_password", "Current password is incorrect.")
    security.check_password_not_email(body.new_password, user.email, "new_password")
    user.hashed_password = security.hash_password(body.new_password)
    user.token_version += 1  # revokes other sessions; this one gets a fresh cookie
    db.commit()
    security.set_session_cookie(response, user)


@router.get("/users/me/preferences", response_model=Preferences)
def get_preferences(user: User = Depends(current_user)):
    return user


@router.patch("/users/me/preferences", response_model=Preferences)
def update_preferences(
    body: Preferences,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    user.mute_broadcasts = body.mute_broadcasts
    db.commit()
    return user


# --- Join approval (user:approve). Declared before /users/{user_id}.


def _not_pending(user: User, decider: User | None) -> HTTPException:
    """FR-ONB-7: tell a late Admin who decided first, and what."""
    who = f"{decider.fname} {decider.lname}" if decider else "Someone"
    verb = {
        AccountStatus.active: "approved",
        AccountStatus.denied: "denied",
    }.get(user.status, f"marked as {user.status.value}")
    return HTTPException(
        409,
        {
            "code": "not_pending",
            "message": f"{who} already {verb} this request.",
            "status": user.status.value,
            "decided_by": user_ref(decider).model_dump() if decider else None,
        },
    )


def _decide(
    db: Session, actor: User, user_id: int, approve: bool, request: Request
) -> User:
    # Of two Admins tapping at once exactly one commits (FR-ONB-7); the other's
    # commit fails on _v and the retry reports who decided.
    try:
        return _decide_once(db, actor, user_id, approve, request)
    except Conflict:
        return _decide_once(db, actor, user_id, approve, request)


def _decide_once(
    db: Session, actor: User, user_id: int, approve: bool, request: Request
) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "User not found.")
    if user.status != AccountStatus.pending:
        decider = db.get(User, user.decided_by) if user.decided_by else None
        raise _not_pending(user, decider)
    user.status = AccountStatus.active if approve else AccountStatus.denied
    user.decided_by = actor.id
    user.decided_at = now()
    kind = "approved" if approve else "denied"
    audit.log(db, actor.id, f"member.{kind}", "user", user.id, request=request)
    notify(
        db,
        [user.id],
        f"member.{kind}",
        f"Welcome, {user.fname}! You can now add things to the shared cart."
        if approve
        else "Your request to join wasn't approved. Please talk to a household Admin.",
        "user",
        user.id,
        data={"fname": user.fname},
    )
    db.commit()
    return user


@router.get("/users/join-requests", response_model=Page[JoinRequest])
def list_join_requests(
    status: AccountStatus = AccountStatus.pending,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _: User = Depends(approve_users),
    db: Session = Depends(get_db),
):
    """Pending requests by default; status=denied lists numbers to clear (FR-ADM-8)."""
    if status not in (AccountStatus.pending, AccountStatus.denied):
        raise security.invalid("status", "Use pending or denied.")
    users = sorted(
        (u for u in db.all(User) if u.status == status),
        key=lambda u: (u.created_at, u.id),
    )
    return Page(
        items=[JoinRequest.model_validate(u) for u in users[offset : offset + limit]],
        total=len(users),
    )


@router.post("/users/{user_id}/approve", response_model=UserDetail)
def approve_member(
    user_id: int,
    request: Request,
    actor: User = Depends(approve_users),
    db: Session = Depends(get_db),
):
    return detail(_decide(db, actor, user_id, True, request))


@router.post("/users/{user_id}/deny", response_model=UserDetail)
def deny_member(
    user_id: int,
    request: Request,
    actor: User = Depends(approve_users),
    db: Session = Depends(get_db),
):
    return detail(_decide(db, actor, user_id, False, request))


@router.post("/users/{user_id}/clear-denial", status_code=204)
def clear_denial(
    user_id: int,
    request: Request,
    actor: User = Depends(approve_users),
    db: Session = Depends(get_db),
):
    """FR-ONB-8: delete a denied account (it never owned anything) so the number can
    ask to join again."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "User not found.")
    if user.status != AccountStatus.denied:
        raise HTTPException(
            409,
            {"code": "not_denied", "message": "Only a denied request can be cleared."},
        )
    before = {
        "phone_number": user.phone_number,
        "fname": user.fname,
        "lname": user.lname,
        "status": user.status.value,
        "decided_by": user.decided_by,
        "decided_at": user.decided_at.isoformat() if user.decided_at else None,
        "created_at": user.created_at.isoformat(),
    }
    audit.log(
        db, actor.id, "member.denial_cleared", "user", user.id, before, None, request
    )
    for n in db.all(Notification, user.id):
        db.delete(n)
    db.delete(user)
    db.commit()


# --- User administration (user:manage)


@router.get(
    "/users",
    response_model=Page[UserAdmin],
    dependencies=[Depends(manage_users)],
)
def list_users(
    q: str | None = Query(None, max_length=100),
    role_id: int | None = None,
    status: AccountStatus | None = None,
    is_active: bool | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    needle = q.casefold() if q else None

    def match(u: User) -> bool:
        if needle and not any(
            needle in (text or "").casefold()
            for text in (u.email, u.phone_number, f"{u.fname} {u.lname}")
        ):
            return False
        return (
            (role_id is None or u.role_id == role_id)
            and (status is None or u.status == status)
            and (is_active is None or u.is_active == is_active)
        )

    users = [u for u in db.all(User) if match(u)]  # id order
    return Page(
        items=[UserAdmin.model_validate(u) for u in users[offset : offset + limit]],
        total=len(users),
    )


@router.get(
    "/users/{user_id}",
    response_model=UserDetail,
    dependencies=[Depends(manage_users)],
)
def get_user(user_id: int, db: Session = Depends(get_db)):
    return detail(_get_user(db, user_id))


@router.patch("/users/{user_id}", response_model=UserDetail)
def update_user(
    user_id: int,
    body: AdminUserUpdate,
    request: Request,
    actor: User = Depends(manage_users),
    db: Session = Depends(get_db),
):
    user = _get_user(db, user_id)
    if (
        {"email", "phone_number"} & body.model_fields_set
        and has_permission(user, "rbac:manage")
        and not has_permission(actor, "rbac:manage")
    ):
        # Their contact details are how their account is recovered.
        raise HTTPException(403, "Missing permission: rbac:manage")
    _update_profile(db, actor, user, body, request)
    db.commit()
    return detail(user)


@router.post("/users/{user_id}/deactivate", response_model=UserDetail)
def deactivate_user(
    user_id: int,
    request: Request,
    actor: User = Depends(manage_users),
    db: Session = Depends(get_db),
):
    _not_self(actor, user_id)
    active = _lock_active_users(db)
    user = _get_user(db, user_id)
    if user.is_active:
        user.is_active = False
        user.token_version += 1  # ends their sessions now
        _keep_a_superadmin(active)
        release_if_not_owner(db, user, actor, request)  # FR-ADM-11
        audit.log(db, actor.id, "user.deactivated", "user", user.id, request=request)
        db.commit()
    return detail(user)


@router.post("/users/{user_id}/reactivate", response_model=UserDetail)
def reactivate_user(
    user_id: int,
    request: Request,
    actor: User = Depends(manage_users),
    db: Session = Depends(get_db),
):
    _not_self(actor, user_id)
    user = _get_user(db, user_id)
    if user.status in (AccountStatus.pending, AccountStatus.denied):
        # Joining goes through approve/deny, never around it.
        raise HTTPException(
            409,
            {
                "code": "not_deactivated",
                "message": "This is a join request; approve or deny it instead.",
            },
        )
    if not user.is_active:
        user.is_active = True
        audit.log(db, actor.id, "user.reactivated", "user", user.id, request=request)
        db.commit()
    return detail(user)


# --- RBAC (rbac:manage)


@router.put("/users/{user_id}/role", response_model=UserDetail)
def set_user_role(
    user_id: int,
    body: RoleAssign,
    request: Request,
    actor: User = Depends(manage_rbac),
    db: Session = Depends(get_db),
):
    _not_self(actor, user_id)
    active = _lock_active_users(db)
    user = _get_user(db, user_id)
    role = db.get(Role, body.role_id)
    if role is None:
        raise security.invalid("role_id", "Unknown role.")
    if role.id != user.role_id:
        before = {"role_id": user.role.id, "role": user.role.name}
        user.role = role
        _keep_a_superadmin(active)
        release_if_not_owner(db, user, actor, request)  # FR-ADM-11
        audit.log(
            db,
            actor.id,
            "user.role_changed",
            "user",
            user.id,
            before,
            {"role_id": role.id, "role": role.name},
            request,
        )
        db.commit()
    return detail(user)


def _override_change(
    db: Session, actor: User, user_id: int, permission: str, allow: bool | None
) -> tuple[User, bool | None]:
    """Set (allow=True/False) or remove (allow=None) an override. Returns the old value."""
    _not_self(actor, user_id)
    active = _lock_active_users(db)
    user = _get_user(db, user_id)
    if not any(p.name == permission for p in db.all(Permission)):
        raise HTTPException(404, "Permission not found.")
    before = user.overrides.get(permission)
    if allow is None:
        user.overrides.pop(permission, None)
    else:
        user.overrides[permission] = allow
    _keep_a_superadmin(active)
    release_if_not_owner(db, user, actor, None)  # FR-ADM-11: e.g. cart:create denied
    return user, before


@router.put("/users/{user_id}/overrides/{permission}", response_model=UserDetail)
def set_override(
    user_id: int,
    permission: str,
    body: OverrideSet,
    request: Request,
    actor: User = Depends(manage_rbac),
    db: Session = Depends(get_db),
):
    user, before = _override_change(db, actor, user_id, permission, body.allow)
    audit.log(
        db,
        actor.id,
        "user.override_set",
        "user",
        user.id,
        {"permission": permission, "allow": before},
        {"permission": permission, "allow": body.allow},
        request,
    )
    db.commit()
    return detail(user)


@router.delete("/users/{user_id}/overrides/{permission}", response_model=UserDetail)
def delete_override(
    user_id: int,
    permission: str,
    request: Request,
    actor: User = Depends(manage_rbac),
    db: Session = Depends(get_db),
):
    user, before = _override_change(db, actor, user_id, permission, None)
    if before is not None:
        audit.log(
            db,
            actor.id,
            "user.override_set",
            "user",
            user.id,
            {"permission": permission, "allow": before},
            {"permission": permission, "allow": None},
            request,
        )
    db.commit()
    return detail(user)


def _apply_role(db: Session, role: Role, changes: dict) -> None:
    if "name" in changes:
        clash = any(
            r.name.lower() == changes["name"].lower() and r.id != role.id
            for r in db.all(Role)
        )
        if clash:
            raise HTTPException(409, "A role with that name already exists.")
        role.name = changes["name"]
    if "parent_id" in changes:
        parent = None
        if changes["parent_id"] is not None:
            parent = db.get(Role, changes["parent_id"])
            if parent is None:
                raise security.invalid("parent_id", "Unknown role.")
        ancestor, seen = parent, set()
        while ancestor is not None and ancestor.id not in seen:
            if ancestor is role:
                raise security.invalid("parent_id", "That parent would create a cycle.")
            seen.add(ancestor.id)
            ancestor = ancestor.parent
        role.parent = parent
    if "permissions" in changes:
        names = set(changes["permissions"])
        unknown = names - {p.name for p in db.all(Permission)}
        if unknown:
            raise security.invalid(
                "permissions", f"Unknown permission(s): {', '.join(sorted(unknown))}"
            )
        role.permissions = sorted(names)


def _role_snapshot(role: Role) -> dict:
    return {
        "name": role.name,
        "parent_id": role.parent.id if role.parent else None,
        "permissions": sorted(role.permissions),
    }


@router.get("/roles", response_model=list[RoleOut], dependencies=[Depends(manage_rbac)])
def list_roles(db: Session = Depends(get_db)):
    return [role_out(r) for r in db.all(Role)]


@router.post("/roles", response_model=RoleOut)
def create_role(
    body: RoleCreate,
    request: Request,
    actor: User = Depends(manage_rbac),
    db: Session = Depends(get_db),
):
    role = Role(name=body.name)
    role._db = db  # so _apply_role can walk role.parent before it is added
    _apply_role(db, role, body.model_dump())
    db.add(role)
    audit.log(
        db,
        actor.id,
        "role.updated",
        "role",
        role.id,
        None,
        _role_snapshot(role),
        request,
    )
    db.commit()
    return role_out(role)


@router.patch("/roles/{role_id}", response_model=RoleOut)
def update_role(
    role_id: int,
    body: RoleUpdate,
    request: Request,
    actor: User = Depends(manage_rbac),
    db: Session = Depends(get_db),
):
    active = _lock_active_users(db)  # a permission/parent edit can strip rbac:manage
    role = db.get(Role, role_id)
    if role is None:
        raise HTTPException(404, "Role not found.")
    before = _role_snapshot(role)
    _apply_role(db, role, body.model_dump(exclude_unset=True))
    _keep_a_superadmin(active)
    for u in active:  # FR-ADM-11: a role that lost cart:create releases its vendors
        release_if_not_owner(db, u, actor, request)
    after = _role_snapshot(role)
    if after != before:
        audit.log(db, actor.id, "role.updated", "role", role.id, before, after, request)
    db.commit()
    return role_out(role)


@router.get(
    "/permissions",
    response_model=list[PermissionOut],
    dependencies=[Depends(manage_rbac)],
)
def list_permissions(db: Session = Depends(get_db)):
    return sorted(db.all(Permission), key=lambda p: p.name)

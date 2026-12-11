from types import SimpleNamespace

from src.auth.models import Role, User
from src.db import Session

# SRS 4.2, plus decision 2026-11-12: Admin also gets catalog:manage; v0.2: Admins
# approve join requests. Each role lists only what it adds to its parent's set.
ROLES = [
    (
        "General User",
        None,
        [
            "user:edit_own",
            "catalog:read",
            "cart:read",
            "cart:edit_own",
            "request:create",
            "history:read",
        ],
    ),
    (
        "Admin",
        "General User",
        [
            "catalog:manage",
            "cart:manage_any",
            "request:resolve",
            "cart:create",
            "cart:checkout",
            "order:export",
            "analytics:view",
            "user:approve",
        ],
    ),
    (
        "Superadmin",
        "Admin",
        [
            "user:manage",
            "cart:delete",
            "rbac:manage",
            "audit:read",
            "cart:manage_all",  # act on any owner's cart (v0.3)
            "vendor:assign",  # give vendors to cart owners (v0.3)
        ],
    ),
]


def effective_permissions(user: User) -> set[str]:
    """Resolve a user's permissions: role-hierarchy union, then per-actor overrides.

    Walk the role's ancestor chain collecting granted permissions, then apply the
    user's overrides last so an explicit deny beats an inherited grant.
    """
    perms: set[str] = set()

    role = user.role
    seen: set[int] = set()
    while (
        role and role.id not in seen
    ):  # ponytail: cycle guard; roles form a tree, but a bad edit could loop
        seen.add(role.id)
        perms |= set(role.permissions)
        role = role.parent

    for name, allow in user.overrides.items():
        if allow:
            perms.add(name)
        else:
            perms.discard(name)

    return perms


def has_permission(user: User, permission: str) -> bool:
    return permission in effective_permissions(user)


BASE_ROLE = "General User"


def role_by_name(db: Session, name: str) -> Role | None:
    return next((r for r in db.all(Role) if r.name == name), None)


def has_console_access(db: Session, user: User) -> bool:
    """FR-AUTH-3: the console is for users with any permission beyond General User's."""
    base = role_by_name(db, BASE_ROLE)
    base_perms = effective_permissions(SimpleNamespace(role=base, overrides={}))
    return bool(effective_permissions(user) - base_perms)


def seed_rbac(db: Session) -> None:
    """Idempotent: the roles and permissions above (was the baseline migration)."""
    from src.auth.models import Permission

    have = {p.name for p in db.all(Permission)}
    roles = {r.name: r for r in db.all(Role)}
    for name, parent, perms in ROLES:
        for perm in perms:
            if perm not in have:
                db.add(Permission(name=perm))
                have.add(perm)
        role = roles.get(name)
        if role is None:
            role = roles[name] = db.add(
                Role(name=name, parent_id=roles[parent].id if parent else None)
            )
        role.permissions = sorted(set(role.permissions) | set(perms))
    db.commit()

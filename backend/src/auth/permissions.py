from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.auth.models import Role, User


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
        perms |= {p.name for p in role.permissions}
        role = role.parent

    for ov in user.overrides:
        if ov.allow:
            perms.add(ov.permission.name)
        else:
            perms.discard(ov.permission.name)

    return perms


def has_permission(user: User, permission: str) -> bool:
    return permission in effective_permissions(user)


BASE_ROLE = "General User"


def has_console_access(db: Session, user: User) -> bool:
    """FR-AUTH-3: the console is for users with any permission beyond General User's."""
    base = db.scalar(select(Role).where(Role.name == BASE_ROLE))
    base_perms = effective_permissions(SimpleNamespace(role=base, overrides=[]))
    return bool(effective_permissions(user) - base_perms)

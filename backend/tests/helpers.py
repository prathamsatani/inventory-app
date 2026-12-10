"""Read helpers for tests: what is stored, through a fresh session."""

from src.audit.models import AuditLog
from src.auth.permissions import role_by_name
from src.db import Session, now


def audit_rows(**eq) -> list[AuditLog]:
    """This month's audit rows (oldest first) whose attributes equal `eq`."""
    rows = Session().all(AuditLog, now().strftime("%Y-%m"))
    return [r for r in rows if all(getattr(r, k) == v for k, v in eq.items())]


def audit_row(**eq) -> AuditLog | None:
    rows = audit_rows(**eq)
    return rows[0] if rows else None


def role_id(name: str) -> int:
    return role_by_name(Session(), name).id


def fresh(obj):
    """The stored version of `obj`, read by a new session (was db.refresh)."""
    part = getattr(obj, obj.pk_field) if obj.pk_field else None
    return Session().get(type(obj), obj.id, part)

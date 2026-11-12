from datetime import datetime
from typing import Optional

from sqlalchemy import ForeignKey, Index, String, func, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.database import Base


class RolePermissionAssociation(Base):
    __tablename__ = "role_permission"
    role_id: Mapped[int] = mapped_column(
        ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True
    )
    permission_id: Mapped[int] = mapped_column(
        ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True
    )


class Role(Base):
    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(
        String(50), unique=True, index=True
    )  # e.g. "Admin", "Manager"
    # Hierarchical RBAC: a role inherits every permission of its ancestor chain.
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("roles.id"), nullable=True)
    parent: Mapped[Optional["Role"]] = relationship(remote_side=[id], lazy="selectin")

    permissions: Mapped[list["Permission"]] = relationship(
        secondary=RolePermissionAssociation.__table__, lazy="selectin"
    )


class Permission(Base):
    __tablename__ = "permissions"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(
        String(100), unique=True, index=True
    )  # e.g. "item:delete"


class UserPermissionOverride(Base):
    """Fine-grained per-actor override on top of the role hierarchy.

    allow=True grants a permission the role chain doesn't give; allow=False
    denies one it does. The (user_id, permission_id) PK makes a conflicting
    allow+deny for the same permission impossible.
    """

    __tablename__ = "user_permission"
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    permission_id: Mapped[int] = mapped_column(
        ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True
    )
    allow: Mapped[bool] = mapped_column(default=True)
    permission: Mapped["Permission"] = relationship(lazy="selectin")


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254))  # stored lower-case
    fname: Mapped[str] = mapped_column(String(50))
    lname: Mapped[str] = mapped_column(String(50))
    contact_number: Mapped[str | None] = mapped_column(String(20))
    region: Mapped[str | None] = mapped_column(String(50))
    hashed_password: Mapped[str] = mapped_column(String(255))
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id"))
    is_active: Mapped[bool] = mapped_column(server_default=true())
    # Bumped on logout / password change / deactivation to revoke every session.
    token_version: Mapped[int] = mapped_column(server_default="0")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now()
    )

    role: Mapped["Role"] = relationship(lazy="selectin")
    overrides: Mapped[list["UserPermissionOverride"]] = relationship(
        lazy="selectin", cascade="all, delete-orphan"
    )
    # No cart_items relationship/cascade: users are deactivated, never deleted (SRS 6.2).


# Case-insensitive uniqueness (FR-AUTH-2).
Index("uq_users_email_lower", func.lower(User.email), unique=True)

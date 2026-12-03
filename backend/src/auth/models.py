import enum
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, Enum, ForeignKey, Index, String, false, func
from sqlalchemy.ext.hybrid import hybrid_property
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


class AccountStatus(str, enum.Enum):
    pending = "pending"  # asked to join on WhatsApp, waiting for an Admin
    active = "active"
    denied = "denied"  # join refused; blocked until an Admin clears it
    deactivated = "deactivated"


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "phone_number IS NOT NULL OR email IS NOT NULL",
            name="ck_users_phone_or_email",
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    # NULL for WhatsApp-only members (no console sign-in).
    email: Mapped[str | None] = mapped_column(String(254))  # stored lower-case
    # E.164 with a leading +. NULL only for console-only accounts made by the CLI.
    phone_number: Mapped[str | None] = mapped_column(String(16), unique=True)
    fname: Mapped[str] = mapped_column(String(50))
    lname: Mapped[str] = mapped_column(String(50))
    contact_number: Mapped[str | None] = mapped_column(String(20))
    region: Mapped[str | None] = mapped_column(String(50))
    hashed_password: Mapped[str | None] = mapped_column(String(255))
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id"))
    status: Mapped[AccountStatus] = mapped_column(
        Enum(AccountStatus, name="account_status"),
        default=AccountStatus.active,
        server_default=AccountStatus.active.value,
    )
    # Who decided a join request, and when (FR-ONB-7).
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None]
    mute_broadcasts: Mapped[bool] = mapped_column(server_default=false())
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
    # Exception: a denied join request is deleted by clear-denial (it owns nothing).

    @hybrid_property
    def is_active(self) -> bool:
        return self.status == AccountStatus.active

    @is_active.inplace.setter
    def _is_active_setter(self, value: bool) -> None:
        self.status = AccountStatus.active if value else AccountStatus.deactivated

    @is_active.inplace.expression
    @classmethod
    def _is_active_expression(cls):
        return cls.status == AccountStatus.active


# Case-insensitive uniqueness (FR-AUTH-2).
Index("uq_users_email_lower", func.lower(User.email), unique=True)

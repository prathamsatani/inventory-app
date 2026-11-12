from typing import List, Optional
from sqlalchemy import String, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship
from src.database import Base
from src.orders.models import OrderHistory


class RolePermissionAssociation(Base):
    __tablename__ = "role_permission"
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True)
    permission_id: Mapped[int] = mapped_column(ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True)


class Role(Base):
    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50), unique=True, index=True)  # e.g. "Admin", "Manager"
    # Hierarchical RBAC: a role inherits every permission of its ancestor chain.
    parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("roles.id"), nullable=True)
    parent: Mapped[Optional["Role"]] = relationship(remote_side=[id], lazy="selectin")

    permissions: Mapped[list["Permission"]] = relationship(
        secondary=RolePermissionAssociation.__table__, lazy="selectin"
    )


class Permission(Base):
    __tablename__ = "permissions"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, index=True)  # e.g. "item:delete"


class UserPermissionOverride(Base):
    """Fine-grained per-actor override on top of the role hierarchy.

    allow=True grants a permission the role chain doesn't give; allow=False
    denies one it does. The (user_id, permission_id) PK makes a conflicting
    allow+deny for the same permission impossible.
    """
    __tablename__ = "user_permission"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    permission_id: Mapped[int] = mapped_column(ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True)
    allow: Mapped[bool] = mapped_column(default=True)
    permission: Mapped["Permission"] = relationship(lazy="selectin")


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    fname: Mapped[str] = mapped_column(String(50), nullable=False)
    lname: Mapped[str] = mapped_column(String(50), nullable=False)
    contact_number: Mapped[str] = mapped_column(String(10), nullable=True)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    region: Mapped[str] = mapped_column(String(50), nullable=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id"), nullable=False)

    role: Mapped["Role"] = relationship(lazy="selectin")
    overrides: Mapped[list["UserPermissionOverride"]] = relationship(
        lazy="selectin", cascade="all, delete-orphan"
    )
    order_history: Mapped[List["OrderHistory"]] = relationship(backref="user", cascade="all, delete-orphan")

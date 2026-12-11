import enum
from dataclasses import field
from datetime import datetime

from src.db import Model, entity, now


class AccountStatus(str, enum.Enum):
    pending = "pending"  # asked to join on WhatsApp, waiting for an Admin
    active = "active"
    denied = "denied"  # join refused; blocked until an Admin clears it
    deactivated = "deactivated"


@entity
class Permission(Model):
    pk = "PERM"
    unique = {"permission_name": lambda p: p.name}  # noqa: RUF012
    id: int | None = None
    name: str


@entity
class Role(Model):
    """Hierarchical RBAC: a role inherits every permission of its ancestor chain.
    `permissions` holds permission names."""

    pk = "ROLE"
    unique = {"role_name": lambda r: r.name.lower()}  # noqa: RUF012
    id: int | None = None
    name: str  # e.g. "Admin"
    parent_id: int | None = None
    permissions: list[str] = field(default_factory=list)

    @property
    def parent(self) -> "Role | None":
        return self._db.get(Role, self.parent_id) if self.parent_id else None

    @parent.setter
    def parent(self, role: "Role | None") -> None:
        self.parent_id = role.id if role else None


@entity
class User(Model):
    pk = "USER"
    unique = {  # noqa: RUF012
        "uq_users_email_lower": lambda u: u.email.lower() if u.email else None,
        "uq_users_phone_number": lambda u: u.phone_number,
    }
    id: int | None = None
    # None for WhatsApp-only members (no console sign-in).
    email: str | None = None  # stored lower-case
    # E.164 with a leading +. None only for console-only accounts made by the CLI.
    phone_number: str | None = None
    fname: str
    lname: str
    contact_number: str | None = None
    region: str | None = None
    hashed_password: str | None = None
    role_id: int
    status: AccountStatus = AccountStatus.active
    # Who decided a join request, and when (FR-ONB-7).
    decided_by: int | None = None
    decided_at: datetime | None = None
    mute_broadcasts: bool = False
    # Shown to members as the name of this owner's carts, e.g. "Groceries" (FR-OWN-4).
    cart_label: str | None = None
    # Bumped on logout / password change / deactivation to revoke every session.
    token_version: int = 0
    # Fine-grained overrides on top of the role chain: permission name -> allow.
    # allow=False denies one the role chain gives.
    overrides: dict[str, bool] = field(default_factory=dict)
    created_at: datetime = field(default_factory=now)
    updated_at: datetime = field(default_factory=now)

    def __post_init__(self):
        if self.phone_number is None and self.email is None:
            raise ValueError("a user needs a phone number or an email")

    @property
    def role(self) -> Role:
        return self._db.get(Role, self.role_id)

    @role.setter
    def role(self, role: Role) -> None:
        self.role_id = role.id

    @property
    def is_active(self) -> bool:
        return self.status == AccountStatus.active

    @is_active.setter
    def is_active(self, value: bool) -> None:
        self.status = AccountStatus.active if value else AccountStatus.deactivated

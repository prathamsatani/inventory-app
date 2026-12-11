from datetime import datetime
from types import SimpleNamespace

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from src.auth.models import AccountStatus, Role, User
from src.auth.permissions import effective_permissions
from src.auth.phone import Phone

# Optional in PATCH bodies, but an explicit null is rejected (columns are NOT NULL).
Name = Field(None, min_length=1, max_length=50)


class RoleRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str


class UserAdmin(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str | None  # None: WhatsApp-only member, no console sign-in yet
    phone_number: str | None
    fname: str
    lname: str
    contact_number: str | None
    region: str | None
    cart_label: str | None = None  # FR-OWN-4
    status: AccountStatus
    is_active: bool  # status == "active"
    created_at: datetime
    role: RoleRef


class Me(UserAdmin):
    permissions: list[str]


class OverrideOut(BaseModel):
    permission: str
    allow: bool


class UserDetail(Me):
    overrides: list[OverrideOut]


class RoleOut(BaseModel):
    id: int
    name: str
    parent_id: int | None
    permissions: list[str]
    effective_permissions: list[str]


class PermissionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str


class ProfileUpdate(BaseModel):
    fname: str = Name
    lname: str = Name
    contact_number: str | None = Field(None, max_length=20)
    region: str | None = Field(None, max_length=50)
    cart_label: str | None = Field(None, max_length=40)  # FR-OWN-4


class AdminUserUpdate(ProfileUpdate):
    email: EmailStr = Field(None, max_length=254)
    phone_number: Phone = None  # FR-ADM-9


class Preferences(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    mute_broadcasts: bool  # FR-NOT-8: cart opened / checked out


class JoinRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    fname: str
    lname: str
    phone_number: str | None
    status: AccountStatus
    requested_at: datetime = Field(validation_alias="created_at")


class PasswordChange(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(min_length=10, max_length=128)


class RoleAssign(BaseModel):
    role_id: int


class OverrideSet(BaseModel):
    allow: bool


class RoleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    parent_id: int | None
    permissions: list[str]


class RoleUpdate(BaseModel):
    name: str = Name
    parent_id: int | None = None
    permissions: list[str] | None = None


def me(user: User) -> Me:
    return Me.model_validate(
        {
            **UserAdmin.model_validate(user).model_dump(),
            "permissions": sorted(effective_permissions(user)),
        }
    )


def detail(user: User) -> UserDetail:
    return UserDetail(
        **me(user).model_dump(),
        overrides=[
            OverrideOut(permission=name, allow=allow)
            for name, allow in user.overrides.items()
        ],
    )


def role_out(role: Role) -> RoleOut:
    return RoleOut(
        id=role.id,
        name=role.name,
        parent_id=role.parent_id,
        permissions=sorted(role.permissions),
        effective_permissions=sorted(
            effective_permissions(SimpleNamespace(role=role, overrides={}))
        ),
    )

from typing import Any, Literal

from pydantic import BaseModel, Field

from src.auth.models import AccountStatus
from src.auth.phone import Phone

Name = Field(min_length=1, max_length=50)


class PhoneIn(BaseModel):
    phone: Phone


class IdentifiedUser(BaseModel):
    id: int
    fname: str
    role: str
    permissions: list[str]


class Identity(BaseModel):
    state: Literal["unknown", "pending", "active", "denied", "deactivated"]
    user: IdentifiedUser | None = None  # active only
    token: str | None = None  # active only: Bearer token for the public API


class JoinIn(BaseModel):
    phone: Phone
    fname: str = Name
    lname: str = Name


class JoinOut(BaseModel):
    user_id: int


class ClaimIn(BaseModel):
    limit: int = Field(20, ge=1, le=100)


class Recipient(BaseModel):
    user_id: int
    phone: str
    fname: str
    status: AccountStatus


class EntityRef(BaseModel):
    type: str | None
    id: int | None


class OutboxItem(BaseModel):
    id: int
    type: str
    message: str
    data: dict[str, Any] | None
    entity: EntityRef
    recipient: Recipient


class ResultIn(BaseModel):
    status: Literal["sent", "failed"]
    wa_message_id: str | None = Field(None, max_length=128)
    error: str | None = Field(None, max_length=2000)


class StatusIn(BaseModel):
    wa_message_id: str = Field(max_length=128)
    status: Literal["delivered", "read", "failed"]

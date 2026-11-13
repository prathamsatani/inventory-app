"""Response shapes shared across domains. Pydantic serialises Decimal as a string
("12.50"), which is the API's money format."""

from pydantic import BaseModel


class UserRef(BaseModel):
    id: int
    name: str  # "First Last"


class Page[T](BaseModel):
    items: list[T]
    total: int


def user_ref(user) -> UserRef:
    return UserRef(id=user.id, name=f"{user.fname} {user.lname}")


def csv_cell(text: str) -> str:
    """Neutralise spreadsheet formulas in free-text cells (CSV injection)."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text

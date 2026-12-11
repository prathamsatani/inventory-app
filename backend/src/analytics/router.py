import csv
import io
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel

from src.analytics import queries
from src.auth.dependencies import get_db, require
from src.db import Session
from src.schemas import UserRef, csv_cell

router = APIRouter(
    prefix="/analytics",
    tags=["analytics"],
    dependencies=[Depends(require("analytics:view"))],
)


class Items[T](BaseModel):
    items: list[T]


class Trend(BaseModel):
    bucket: str
    label: str
    spend: Decimal
    quantity: int
    distinct_products: int
    distinct_contributors: int


class TopProduct(BaseModel):
    product_id: int
    product_name: str
    quantity: int
    spend: Decimal


class VendorSpend(BaseModel):
    vendor_id: int
    vendor_name: str
    spend: Decimal
    quantity: int


class ProductRef(BaseModel):
    id: int
    name: str


class Rule(BaseModel):
    a: ProductRef
    b: ProductRef
    support: float
    confidence: float
    lift: float


class Basket(BaseModel):
    baskets: int
    items: list[Rule]


class Participation(BaseModel):
    user: UserRef
    carts: int
    items: int


class OwnerSpend(BaseModel):
    owner: UserRef
    spend: Decimal
    quantity: int
    carts: int


class Suggestion(BaseModel):
    product_id: int
    product_name: str
    vendor_name: str
    carts_ordered_in: int


class Filters:
    def __init__(
        self,
        d_from: date | None = Query(None, alias="from"),
        d_to: date | None = Query(None, alias="to"),
        format: Literal["json", "csv"] = "json",
        owner_id: int | None = None,
        db: Session = Depends(get_db),
    ):
        self.db, self.d_from, self.d_to, self.csv = db, d_from, d_to, format == "csv"
        self.owner = {"owner_id": owner_id}  # FR-ANL-3: filter by cart owner


def _csv(name: str, rows: list[dict]) -> Response:
    """CSV of the flat query rows (nested JSON fields appear as a_id, user_name...)."""
    buf = io.StringIO()
    if rows:
        writer = csv.DictWriter(buf, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(
            {k: csv_cell(v) if isinstance(v, str) else v for k, v in r.items()}
            for r in rows
        )
    return Response(
        buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
    )


@router.get("/trends", response_model=Items[Trend])
def trends(bucket: Literal["month", "cart"] = "month", f: Filters = Depends()):
    rows = queries.trends(f.db, f.d_from, f.d_to, bucket, **f.owner)
    return _csv("trends", rows) if f.csv else {"items": rows}


@router.get("/top-products", response_model=Items[TopProduct])
def top_products(
    by: Literal["quantity", "spend"] = "quantity",
    limit: int = Query(10, ge=1, le=200),
    f: Filters = Depends(),
):
    rows = queries.top_products(f.db, f.d_from, f.d_to, by, limit, **f.owner)
    return _csv("top-products", rows) if f.csv else {"items": rows}


@router.get("/vendors", response_model=Items[VendorSpend])
def vendors(f: Filters = Depends()):
    rows = queries.vendors(f.db, f.d_from, f.d_to, **f.owner)
    return _csv("vendors", rows) if f.csv else {"items": rows}


@router.get("/basket", response_model=Basket)
def basket(
    min_support: float = Query(0.1, ge=0, le=1),
    min_confidence: float = Query(0.3, ge=0, le=1),
    unit: Literal["cart", "user"] = "cart",
    f: Filters = Depends(),
):
    total, rows = queries.basket(
        f.db, f.d_from, f.d_to, unit, min_support, min_confidence, **f.owner
    )
    if f.csv:
        return _csv("basket", rows)
    items = [
        {
            "a": {"id": r["a_id"], "name": r["a_name"]},
            "b": {"id": r["b_id"], "name": r["b_name"]},
            "support": r["support"],
            "confidence": r["confidence"],
            "lift": r["lift"],
        }
        for r in rows
    ]
    return {"baskets": total, "items": items}


@router.get("/participation", response_model=Items[Participation])
def participation(f: Filters = Depends()):
    rows = queries.participation(f.db, f.d_from, f.d_to, **f.owner)
    if f.csv:
        return _csv("participation", rows)
    items = [
        {
            "user": {"id": r["user_id"], "name": r["user_name"]},
            "carts": r["carts"],
            "items": r["items"],
        }
        for r in rows
    ]
    return {"items": items}


@router.get("/suggestions", response_model=Items[Suggestion])
def suggestions(f: Filters = Depends()):
    rows = queries.suggestions(f.db, f.d_from, f.d_to, **f.owner)
    return _csv("suggestions", rows) if f.csv else {"items": rows}


@router.get("/owners", response_model=Items[OwnerSpend])
def owners(f: Filters = Depends()):
    rows = queries.owners(f.db, f.d_from, f.d_to, **f.owner)
    if f.csv:
        return _csv("owners", rows)
    items = [
        {
            "owner": {"id": r["owner_id"], "name": r["owner_name"]},
            "spend": r["spend"],
            "quantity": r["quantity"],
            "carts": r["carts"],
        }
        for r in rows
    ]
    return {"items": items}

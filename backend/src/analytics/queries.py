"""Analytics (design 6.8, AD-6), computed in Python on request.

Every report starts from `_lines`: active items of ordered carts, with snapshot
prices and names, optionally limited to ordered_at in [d_from, d_to] (both inclusive
dates, UTC).
# ponytail: reads every ordered cart's lines per request; fine for a household,
# keep running totals on the cart items if it ever gets slow.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import permutations

from src import config
from src.auth.models import User
from src.carts.models import Cart, CartItem, CartStatus, ItemStatus
from src.config import day_start
from src.db import Session


@dataclass
class Line:
    cart_id: int
    user_id: int
    product_id: int
    quantity: int
    product_name: str
    vendor_id: int
    vendor_name: str
    spend: Decimal
    ordered_at: datetime
    title: str | None


def _lines(
    db: Session, d_from: date | None, d_to: date | None, owner_id: int | None = None
) -> list[Line]:
    lo = day_start(d_from) if d_from else None
    hi = day_start(d_to + timedelta(days=1)) if d_to else None
    out = []
    for c in db.all(Cart):
        if c.status != CartStatus.ordered:
            continue
        if (lo and c.ordered_at < lo) or (hi and c.ordered_at >= hi):
            continue
        if owner_id is not None and c.owner_id != owner_id:
            continue
        for i in db.all(CartItem, c.id):
            if i.status == ItemStatus.active:
                out.append(
                    Line(
                        i.cart_id,
                        i.user_id,
                        i.product_id,
                        i.quantity,
                        i.snap_product_name,
                        i.snap_vendor_id,
                        i.snap_vendor_name,
                        i.quantity * i.snap_unit_price,
                        c.ordered_at,
                        c.title,
                    )
                )
    return out


def _latest(lines: list[Line], key: str, attr: str) -> dict:
    """Snapshot names can differ between carts; report the most recent one."""
    out = {}
    for line in sorted(lines, key=lambda x: x.ordered_at):
        out[getattr(line, key)] = getattr(line, attr)
    return out


def trends(db, d_from, d_to, bucket: str, *, owner_id=None):
    groups: dict[str, list[Line]] = defaultdict(list)
    labels = {}
    for line in sorted(_lines(db, d_from, d_to, owner_id), key=lambda x: x.ordered_at):
        local = line.ordered_at.astimezone(config.settings.tz)
        if bucket == "month":
            key = local.strftime("%Y-%m")
            label = local.strftime("%b %Y")
        else:
            key = str(line.cart_id)
            name = line.title or f"Cart #{line.cart_id}"
            label = f"{name} ({local.strftime('%Y-%m-%d')})"
        groups[key].append(line)
        labels.setdefault(key, label)
    return [
        {
            "bucket": key,
            "label": labels[key],
            "spend": sum(x.spend for x in rows),
            "quantity": sum(x.quantity for x in rows),
            "distinct_products": len({x.product_id for x in rows}),
            "distinct_contributors": len({x.user_id for x in rows}),
        }
        for key, rows in groups.items()  # first-seen order = min(ordered_at)
    ]


def _totals(lines: list[Line], key: str) -> tuple[Counter, dict]:
    qty, spend = Counter(), defaultdict(Decimal)
    for line in lines:
        qty[getattr(line, key)] += line.quantity
        spend[getattr(line, key)] += line.spend
    return qty, spend


def top_products(db, d_from, d_to, by: str, limit: int, *, owner_id=None):
    lines = _lines(db, d_from, d_to, owner_id)
    qty, spend = _totals(lines, "product_id")
    names = _latest(lines, "product_id", "product_name")
    rows = [
        {
            "product_id": p,
            "product_name": names[p],
            "quantity": qty[p],
            "spend": spend[p],
        }
        for p in qty
    ]
    if by == "quantity":
        rows.sort(key=lambda r: (-r["quantity"], -r["spend"], r["product_id"]))
    else:
        rows.sort(key=lambda r: (-r["spend"], -r["quantity"], r["product_id"]))
    return rows[:limit]


def vendors(db, d_from, d_to, *, owner_id=None):
    lines = _lines(db, d_from, d_to, owner_id)
    qty, spend = _totals(lines, "vendor_id")
    names = _latest(lines, "vendor_id", "vendor_name")
    rows = [
        {"vendor_id": v, "vendor_name": names[v], "spend": spend[v], "quantity": qty[v]}
        for v in qty
    ]
    return sorted(rows, key=lambda r: (-r["spend"], r["vendor_id"]))


def basket(
    db,
    d_from,
    d_to,
    unit: str,
    min_support: float,
    min_confidence: float,
    *,
    owner_id=None,
):
    """Returns (number of baskets, directional rules A -> B). Design Appendix B.2."""
    lines = _lines(db, d_from, d_to, owner_id)
    baskets: dict[str, set[int]] = defaultdict(set)
    for line in lines:
        b = str(line.cart_id) if unit == "cart" else f"{line.cart_id}:{line.user_id}"
        baskets[b].add(line.product_id)
    total = len(baskets)
    item = Counter(p for products in baskets.values() for p in products)
    pair = Counter(
        ab for products in baskets.values() for ab in permutations(products, 2)
    )
    names = _latest(lines, "product_id", "product_name")
    rules = []
    for (a, b), both in pair.items():
        support, confidence = both / total, both / item[a]
        if support >= min_support and confidence >= min_confidence:
            rules.append(
                {
                    "a_id": a,
                    "a_name": names[a],
                    "b_id": b,
                    "b_name": names[b],
                    "support": support,
                    "confidence": confidence,
                    "lift": confidence / (item[b] / total),
                }
            )
    rules.sort(key=lambda r: (-r["lift"], -r["support"], r["a_id"], r["b_id"]))
    return total, rules[:50]


def participation(db, d_from, d_to, *, owner_id=None):
    lines = _lines(db, d_from, d_to, owner_id)
    users = {u.id: u for u in db.all(User)}
    carts, items = defaultdict(set), Counter()
    for line in lines:
        carts[line.user_id].add(line.cart_id)
        items[line.user_id] += line.quantity
    rows = [
        {
            "user_id": uid,
            "user_name": f"{users[uid].fname} {users[uid].lname}",
            "carts": len(carts[uid]),
            "items": items[uid],
        }
        for uid in carts
        if uid in users
    ]
    return sorted(rows, key=lambda r: (-r["carts"], -r["items"], r["user_id"]))


def suggestions(db, d_from, d_to, *, owner_id=None):
    """Products in at least half of the last 6 ordered carts (FR-ANL-7)."""
    lines = _lines(db, d_from, d_to, owner_id)
    last = {}
    for line in lines:
        last[line.cart_id] = max(
            last.get(line.cart_id, line.ordered_at), line.ordered_at
        )
    recent = set(sorted(last, key=last.get, reverse=True)[:6])
    mine = [x for x in lines if x.cart_id in recent]
    carts = defaultdict(set)
    for line in mine:
        carts[line.product_id].add(line.cart_id)
    pnames = _latest(mine, "product_id", "product_name")
    vnames = _latest(mine, "product_id", "vendor_name")
    rows = [
        {
            "product_id": p,
            "product_name": pnames[p],
            "vendor_name": vnames[p],
            "carts_ordered_in": len(c),
        }
        for p, c in carts.items()
        if len(c) * 2 >= len(recent)
    ]
    return sorted(rows, key=lambda r: (-r["carts_ordered_in"], r["product_name"]))


def owners(db, d_from, d_to, *, owner_id=None):
    """Spend per cart owner (FR-ANL-3)."""
    lines = _lines(db, d_from, d_to, owner_id)
    owner_of = {c.id: c.owner_id for c in db.all(Cart)}
    users = {u.id: u for u in db.all(User)}
    spend, qty, carts = Counter(), Counter(), defaultdict(set)
    for line in lines:
        o = owner_of[line.cart_id]
        spend[o] += line.spend
        qty[o] += line.quantity
        carts[o].add(line.cart_id)
    rows = [
        {
            "owner_id": o,
            "owner_name": f"{users[o].fname} {users[o].lname}",
            "spend": spend[o],
            "quantity": qty[o],
            "carts": len(carts[o]),
        }
        for o in spend
        if o in users
    ]
    return sorted(rows, key=lambda r: (-r["spend"], r["owner_id"]))

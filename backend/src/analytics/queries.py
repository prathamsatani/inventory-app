"""Analytics SQL (design 6.8, AD-6): plain parameterised SQL, computed on request.

Every query starts from LINES: active items of ordered carts, with snapshot prices
and names, optionally limited to ordered_at in [d_from, d_to] (both inclusive dates).
"""

from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

LINES = """
WITH lines AS (
  SELECT ci.cart_id, ci.user_id, ci.product_id, ci.quantity,
         ci.snap_product_name, ci.snap_vendor_id, ci.snap_vendor_name,
         ci.quantity * ci.snap_unit_price AS spend,
         c.ordered_at, c.title
  FROM cart_items ci JOIN carts c ON c.id = ci.cart_id
  WHERE c.status = 'ordered' AND ci.status = 'active'
    AND (CAST(:d_from AS date) IS NULL OR c.ordered_at >= CAST(:d_from AS date))
    AND (CAST(:d_to AS date) IS NULL OR c.ordered_at < CAST(:d_to AS date) + 1)
)
"""

# Snapshot names can differ between carts; report the most recent one.
LATEST = "(array_agg({col} ORDER BY ordered_at DESC))[1]"

TREND_BUCKETS = {
    "month": (
        "to_char(date_trunc('month', ordered_at), 'YYYY-MM')",
        "to_char(date_trunc('month', ordered_at), 'Mon YYYY')",
    ),
    "cart": (
        "cart_id::text",
        "COALESCE(title, 'Cart #' || cart_id) || ' (' || to_char(ordered_at, 'YYYY-MM-DD') || ')'",
    ),
}

BASKET_UNITS = {"cart": "cart_id::text", "user": "cart_id || ':' || user_id"}


def _rows(db: Session, sql: str, d_from: date | None, d_to: date | None, **params):
    result = db.execute(text(LINES + sql), {"d_from": d_from, "d_to": d_to, **params})
    return [dict(r) for r in result.mappings()]


def trends(db, d_from, d_to, bucket: str):
    key, label = TREND_BUCKETS[bucket]
    return _rows(
        db,
        f"""
        SELECT {key} AS bucket, min({label}) AS label,
               sum(spend) AS spend, sum(quantity) AS quantity,
               count(DISTINCT product_id) AS distinct_products,
               count(DISTINCT user_id) AS distinct_contributors
        FROM lines GROUP BY 1 ORDER BY min(ordered_at)
        """,
        d_from,
        d_to,
    )


def top_products(db, d_from, d_to, by: str, limit: int):
    order = {
        "quantity": "quantity DESC, spend DESC",
        "spend": "spend DESC, quantity DESC",
    }
    return _rows(
        db,
        f"""
        SELECT product_id, {LATEST.format(col="snap_product_name")} AS product_name,
               sum(quantity) AS quantity, sum(spend) AS spend
        FROM lines GROUP BY product_id
        ORDER BY {order[by]}, product_id LIMIT :limit
        """,
        d_from,
        d_to,
        limit=limit,
    )


def vendors(db, d_from, d_to):
    return _rows(
        db,
        f"""
        SELECT snap_vendor_id AS vendor_id,
               {LATEST.format(col="snap_vendor_name")} AS vendor_name,
               sum(spend) AS spend, sum(quantity) AS quantity
        FROM lines GROUP BY snap_vendor_id ORDER BY spend DESC, vendor_id
        """,
        d_from,
        d_to,
    )


def _basket_ctes(unit: str) -> str:
    # Design Appendix B.2, with names taken from snapshots.
    return f""",
    baskets AS (SELECT DISTINCT {BASKET_UNITS[unit]} AS basket, product_id FROM lines),
    n AS (SELECT count(DISTINCT basket)::numeric AS total FROM baskets),
    item AS (SELECT product_id, count(*) AS cnt FROM baskets GROUP BY product_id),
    names AS (
      SELECT product_id, {LATEST.format(col="snap_product_name")} AS name
      FROM lines GROUP BY product_id
    ),
    pair AS (
      SELECT a.product_id AS a, b.product_id AS b, count(*) AS both_cnt
      FROM baskets a JOIN baskets b ON a.basket = b.basket AND a.product_id <> b.product_id
      GROUP BY 1, 2
    )
    """


def basket(db, d_from, d_to, unit: str, min_support: float, min_confidence: float):
    """Returns (number of baskets, directional rules A -> B)."""
    ctes = _basket_ctes(unit)
    total = _rows(db, ctes + "SELECT total FROM n", d_from, d_to)[0]["total"]
    rules = _rows(
        db,
        ctes
        + """
        SELECT p.a AS a_id, na.name AS a_name, p.b AS b_id, nb.name AS b_name,
               (p.both_cnt / n.total)::float8 AS support,
               (p.both_cnt::numeric / ia.cnt)::float8 AS confidence,
               ((p.both_cnt::numeric / ia.cnt) / (ib.cnt / n.total))::float8 AS lift
        FROM pair p
        JOIN item ia ON ia.product_id = p.a
        JOIN item ib ON ib.product_id = p.b
        JOIN names na ON na.product_id = p.a
        JOIN names nb ON nb.product_id = p.b
        CROSS JOIN n
        WHERE p.both_cnt / n.total >= :min_support
          AND p.both_cnt::numeric / ia.cnt >= :min_confidence
        ORDER BY lift DESC, support DESC, p.a, p.b
        LIMIT 50
        """,
        d_from,
        d_to,
        min_support=min_support,
        min_confidence=min_confidence,
    )
    return int(total), rules


def participation(db, d_from, d_to):
    return _rows(
        db,
        """
        SELECT u.id AS user_id, u.fname || ' ' || u.lname AS user_name,
               count(DISTINCT l.cart_id) AS carts, sum(l.quantity) AS items
        FROM lines l JOIN users u ON u.id = l.user_id
        GROUP BY u.id ORDER BY carts DESC, items DESC, u.id
        """,
        d_from,
        d_to,
    )


def suggestions(db, d_from, d_to):
    """Products in at least half of the last 6 ordered carts (FR-ANL-7)."""
    return _rows(
        db,
        f""",
        recent AS (
          SELECT cart_id FROM lines GROUP BY cart_id ORDER BY max(ordered_at) DESC LIMIT 6
        )
        SELECT product_id, {LATEST.format(col="snap_product_name")} AS product_name,
               {LATEST.format(col="snap_vendor_name")} AS vendor_name,
               count(DISTINCT cart_id) AS carts_ordered_in
        FROM lines WHERE cart_id IN (SELECT cart_id FROM recent)
        GROUP BY product_id
        HAVING count(DISTINCT cart_id) * 2 >= (SELECT count(*) FROM recent)
        ORDER BY carts_ordered_in DESC, product_name
        """,
        d_from,
        d_to,
    )

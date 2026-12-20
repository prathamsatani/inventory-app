"""Utility templates for notifications (design 7.10).

Meta's rules shaped the wording: a body may not start or end with a parameter, and
each needs an example. Submit or check them with
    uv run python -m src.whatsapp.templates submit|status
(uses WA_BUSINESS_ACCOUNT_ID and WA_ACCESS_TOKEN from the environment / bot/.env).
"""

import json
import sys
from dataclasses import dataclass, field
from typing import Any

LANGUAGE = "en"


@dataclass(frozen=True)
class Template:
    name: str
    body: str  # {{1}}, {{2}}… in order
    example: tuple[str, ...] = ()
    buttons: tuple[str, ...] = ()  # quick replies; payloads are set when sending
    # notification type -> how to fill the parameters from (data, recipient fname)
    types: tuple[str, ...] = field(default=())


TEMPLATES = (
    Template(
        "cart_opened",
        "A new shared cart is open: {{1}}. Reply here to add what you need.",
        ("Weekly groceries",),
        ("Show cart",),
        ("cart.created",),
    ),
    Template(
        "cart_ordered",
        "The shared cart {{1}} has been ordered by {{2}}, with a total of {{3}}. "
        "Thank you!",
        ("Weekly groceries", "Priya Shah", "$84.20"),
        types=("cart.checked_out",),
    ),
    Template(
        "item_changed",
        "Your item {{1}} in the shared cart was changed by {{2}}: {{3}}. "
        "Reply here if you have questions.",
        ("Oat milk", "Priya Shah", "quantity 2 → 1"),
        types=("item.changed_by_admin", "item.removed_by_admin"),
    ),
    Template(
        "request_resolved",
        "Your request “{{1}}” was added to the shared cart as {{2}} ({{3}} each). "
        "Reply here to change it.",
        ("oat milk", "Oatly Barista 1 L", "$3.49"),
        types=("request.resolved",),
    ),
    Template(
        "request_rejected",
        "Your request “{{1}}” was not added to the shared cart: {{2}}. "
        "Reply here if you have questions.",
        ("oat milk", "we still have some"),
        types=("request.rejected",),
    ),
    Template(
        "request_submitted",
        "New item request: {{1}} asked for “{{2}}” (quantity {{3}}). "
        "Tap Review to decide.",
        ("Priya Shah", "oat milk", "2"),
        ("Review",),
        ("request.submitted",),
    ),
    Template(
        "join_requested",
        "New join request: {{1}} ({{2}}) wants to join the household ordering chat.",
        ("Priya Shah", "+1 555 010 1234"),
        ("Approve", "Deny"),
        ("member.join_requested",),
    ),
    Template(
        "member_approved",
        "Your request to join the household ordering chat was approved, {{1}}. "
        "You can now add items to the shared cart.",
        ("Priya",),
        types=("member.approved",),
    ),
    Template(
        "join_denied",
        "Your request to join wasn't approved. Please talk to a household Admin.",
        types=("member.denied",),
    ),
    Template(
        "vendor_unowned",
        "The shop {{1}} has no owner ({{2}}). "
        "Give it to an Admin so members can order from it.",
        ("Costco", "a member asked for one of its products"),
        types=("vendor.unowned",),
    ),
)

BY_TYPE = {t: tpl for tpl in TEMPLATES for t in tpl.types}


def money(amount: Any, currency: str) -> str:
    try:
        value = f"{float(amount):,.2f}"
    except (TypeError, ValueError):
        return str(amount)
    return f"${value}" if currency == "USD" else f"{value} {currency}"


def parameters(item: dict[str, Any], currency: str) -> list[str] | None:
    """Template parameters for an outbox row, or None when its data is incomplete."""
    d = item.get("data") or {}
    kind = item.get("type")
    fname = d.get("fname") or (item.get("recipient") or {}).get("fname") or "there"
    values = {
        "cart.created": [d.get("cart")],
        "cart.checked_out": [
            d.get("cart"),
            d.get("by"),
            money(d.get("total"), currency),
        ],
        "item.changed_by_admin": [d.get("product"), d.get("by"), d.get("change")],
        "item.removed_by_admin": [d.get("product"), d.get("by"), d.get("change")],
        "request.resolved": [
            d.get("request"),
            d.get("product"),
            money(d.get("price"), currency),
        ],
        "request.rejected": [d.get("request"), d.get("reason") or "no reason given"],
        "request.submitted": [d.get("by"), d.get("request"), d.get("quantity")],
        "member.join_requested": [d.get("name"), d.get("phone")],
        "member.approved": [fname],
        "member.denied": [],
        "vendor.unowned": [d.get("vendor"), d.get("why")],
    }.get(kind)
    if values is None or any(v in (None, "") for v in values):
        return None
    # Meta rejects parameters with newlines, tabs or more than 4 spaces in a row.
    return [" ".join(str(v).split())[:200] for v in values]


def button_payloads(item: dict[str, Any]) -> list[str]:
    d = item.get("data") or {}
    kind = item.get("type")
    if kind == "member.join_requested" and isinstance(d.get("user_id"), int):
        return [f"approve:{d['user_id']}", f"deny:{d['user_id']}"]
    if kind == "request.submitted":
        # The request lands in an Admin's cart or on the triage list; say which, so the
        # agent looks in the right place.
        e = item.get("entity") or {}
        return [
            f"review:cart:{e['id']}" if e.get("type") == "cart" else "review:triage"
        ]
    if kind == "cart.created":
        return ["show_cart"]
    return []


def definition(t: Template) -> dict[str, Any]:
    body: dict[str, Any] = {"type": "BODY", "text": t.body}
    if t.example:
        body["example"] = {"body_text": [list(t.example)]}
    components: list[dict[str, Any]] = [body]
    if t.buttons:
        components.append(
            {
                "type": "BUTTONS",
                "buttons": [{"type": "QUICK_REPLY", "text": b} for b in t.buttons],
            }
        )
    return {
        "name": t.name,
        "language": LANGUAGE,
        "category": "UTILITY",
        "components": components,
    }


def _graph(method: str, path: str, body: dict | None = None) -> dict:
    import httpx

    from src.config import Settings

    s = Settings()
    r = httpx.request(
        method,
        f"{s.wa_graph_base}/{s.wa_graph_version}/{s.wa_business_account_id}/{path}",
        headers={"Authorization": f"Bearer {s.wa_access_token.get_secret_value()}"},
        json=body,
        timeout=30,
    )
    return r.json()


def main(argv: list[str]) -> None:
    cmd = argv[0] if argv else "status"
    existing = {
        t["name"]: t["status"]
        for t in _graph("GET", "message_templates?fields=name,status&limit=200").get(
            "data", []
        )
    }
    for t in TEMPLATES:
        if cmd == "submit" and t.name not in existing:
            r = _graph("POST", "message_templates", definition(t))
            status = r.get("status") or json.dumps(r.get("error", r))[:300]
        else:
            status = existing.get(t.name, "not submitted")
        print(f"{t.name:18} {status}")


if __name__ == "__main__":
    main(sys.argv[1:])

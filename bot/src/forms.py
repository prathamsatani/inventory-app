"""WhatsApp Flows: native forms inside the chat.

Each form is a Flow JSON file in bot/flows/<name>.json, published to Meta under the
same name, and sent by name (no Flow ids to configure). A form needs no endpoint:
data it shows (a pre-filled name, the shop list) goes along in the message, and the
answers come back as one `nfm_reply` message whose flow_token is the form's name.

Submitting a form is the member's confirmation, so a submission runs the tool of the
same name at once (Run.form). Forms are off until WA_FORMS=true; publish them first:
    uv run python -m src.forms publish|status
"""

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.whatsapp.client import WhatsApp

FLOWS = Path(__file__).resolve().parent.parent / "flows"


@dataclass(frozen=True)
class Form:
    screen: str  # the Flow's first screen id
    cta: str  # the button that opens it (max 30 characters)
    body: str
    category: str  # Meta's Flow category


FORMS = {
    "join": Form(
        "JOIN",
        "Fill in details",
        "Hi! I'm the household ordering assistant. To join, an Admin needs to "
        "approve you.\n\nTap *Fill in details* below, or just type your first and "
        "last name.",
        "SIGN_UP",
    ),
    "request_item": Form(
        "REQUEST",
        "Request an item",
        "Tap below to tell the Admins what you need.",
        "OTHER",
    ),
    "add_product": Form(
        "PRODUCT",
        "Add a product",
        "Tap below to add a product to the catalog.",
        "OTHER",
    ),
}


async def send(wa: WhatsApp, phone: str, name: str, data: dict) -> str:
    f = FORMS[name]
    return await wa.send_flow(phone, f.body, f.cta, name, f.screen, data)


def parse(raw: str) -> tuple[str, dict[str, Any]]:
    """(form name, answers) from nfm_reply.response_json; ("", {}) if unreadable.
    Empty optional fields are dropped."""
    try:
        answers = json.loads(raw)
    except ValueError:
        return "", {}
    if not isinstance(answers, dict):
        return "", {}
    name = str(answers.pop("flow_token", ""))
    return name, {k: v for k, v in answers.items() if v not in (None, "")}


def _flow(method: str, path: str, **kw) -> dict:
    """Graph API call on a Flow itself (not under the WABA)."""
    import httpx

    from src.config import Settings

    s = Settings()
    token = s.wa_access_token.get_secret_value()
    r = httpx.request(
        method,
        f"{s.wa_graph_base}/{s.wa_graph_version}/{path}",
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
        **kw,
    )
    return r.json()


def _outcome(r: dict) -> str:
    errors = r.get("validation_errors") or r.get("error")
    return json.dumps(errors)[:500] if errors else "PUBLISHED"


def main(argv: list[str]) -> None:
    from src.whatsapp.templates import _graph

    cmd = argv[0] if argv else "status"
    existing = {
        f["name"]: f
        for f in _graph("GET", "flows?fields=name,status&limit=100").get("data", [])
    }
    for name, f in FORMS.items():
        flow_json = (FLOWS / f"{name}.json").read_text()
        old = existing.get(name)
        if cmd == "publish" and old is None:
            status = _outcome(
                _graph(
                    "POST",
                    "flows",
                    {
                        "name": name,
                        "categories": [f.category],
                        "flow_json": flow_json,
                        "publish": True,
                    },
                )
            )
        elif cmd == "publish" and old.get("status") == "DRAFT":
            # A draft (an earlier publish was refused): upload this JSON, publish it.
            up = _flow(
                "POST",
                f"{old['id']}/assets",
                data={"name": "flow.json", "asset_type": "FLOW_JSON"},
                files={"file": ("flow.json", flow_json, "application/json")},
            )
            status = (
                _outcome(up) if up.get("validation_errors") or up.get("error") else ""
            )
            status = status or _outcome(_flow("POST", f"{old['id']}/publish"))
        else:
            status = old.get("status") if old else "not published"
        print(f"{name:14} {status}")
    # A published Flow can't be edited: to change one, deprecate it in WhatsApp
    # Manager, rename it there, and publish again.


if __name__ == "__main__":
    main(sys.argv[1:])

"""Webhook signature check and payload parsing (design 7.1). Pure functions."""

import hashlib
import hmac
import re
from dataclasses import dataclass
from typing import Any

_WA_ID = re.compile(r"[1-9]\d{6,14}")  # E.164 without the "+"


def valid_signature(app_secret: bytes, body: bytes, header: str | None) -> bool:
    """X-Hub-Signature-256 is "sha256=<hex HMAC of the raw body>" (NFR-SEC-9)."""
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret, body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


def phone_from_wa_id(wa_id: Any) -> str | None:
    """The sender's number is "+" + wa_id; anything else is not a phone we accept."""
    if isinstance(wa_id, str) and _WA_ID.fullmatch(wa_id):
        return "+" + wa_id
    return None


@dataclass(frozen=True)
class Inbound:
    wa_message_id: str
    phone: str
    type: str
    message: dict[str, Any]
    profile_name: str | None


@dataclass(frozen=True)
class StatusUpdate:
    wa_message_id: str
    status: str  # sent | delivered | read | failed


def parse(
    payload: Any, phone_number_id: str
) -> tuple[list[Inbound], list[StatusUpdate]]:
    """Messages and delivery statuses for our number. Malformed parts are skipped,
    never raised: Meta must get its 200 even for events we don't understand."""
    messages: list[Inbound] = []
    statuses: list[StatusUpdate] = []
    if (
        not isinstance(payload, dict)
        or payload.get("object") != "whatsapp_business_account"
    ):
        return messages, statuses
    for entry in _list(payload.get("entry")):
        for change in _list(_dict(entry).get("changes")):
            change = _dict(change)
            value = _dict(change.get("value"))
            if change.get("field") != "messages":
                continue
            if (
                str(_dict(value.get("metadata")).get("phone_number_id"))
                != phone_number_id
            ):
                continue  # another number on the same app
            names = {
                c.get("wa_id"): _dict(c.get("profile")).get("name")
                for c in map(_dict, _list(value.get("contacts")))
            }
            for m in map(_dict, _list(value.get("messages"))):
                phone = phone_from_wa_id(m.get("from"))
                mid, mtype = m.get("id"), m.get("type")
                if not (phone and isinstance(mid, str) and isinstance(mtype, str)):
                    continue
                if m.get("group_id"):
                    continue  # 1:1 chats only
                name = names.get(m.get("from"))
                messages.append(
                    Inbound(
                        wa_message_id=mid[:128],
                        phone=phone,
                        type=mtype[:32],
                        message=m,
                        profile_name=name if isinstance(name, str) else None,
                    )
                )
            for s in map(_dict, _list(value.get("statuses"))):
                if isinstance(s.get("id"), str) and isinstance(s.get("status"), str):
                    statuses.append(StatusUpdate(s["id"], s["status"]))
    return messages, statuses


# What the bot does with a message, by type (design 7.2, 7.8).
TEXT, BUTTON, FORM, IMAGE, VOICE, UNSUPPORTED, IGNORE = (
    "text",
    "button",
    "form",
    "image",
    "voice",
    "unsupported",
    "ignore",
)


def classify(message: dict[str, Any]) -> tuple[str, str]:
    """(kind, value): the text, the button payload, a form's response_json, or the
    image caption."""
    mtype = message.get("type")
    if mtype == "text":
        body = _dict(message.get("text")).get("body")
        return (TEXT, body) if isinstance(body, str) and body.strip() else (IGNORE, "")
    if mtype == "interactive":
        inter = _dict(message.get("interactive"))
        if inter.get("type") == "nfm_reply":  # a submitted form (src/forms.py)
            answers = _dict(inter.get("nfm_reply")).get("response_json")
            return (FORM, answers) if isinstance(answers, str) else (UNSUPPORTED, "")
        reply = _dict(inter.get("button_reply") or inter.get("list_reply"))
        rid = reply.get("id")
        return (BUTTON, rid) if isinstance(rid, str) else (UNSUPPORTED, "")
    if mtype == "button":  # quick-reply button on a template (M11)
        payload = _dict(message.get("button")).get("payload")
        return (BUTTON, payload) if isinstance(payload, str) else (UNSUPPORTED, "")
    if mtype == "image":
        caption = _dict(message.get("image")).get("caption")
        return IMAGE, caption if isinstance(caption, str) else ""
    if mtype == "audio":
        return VOICE, ""
    if mtype in ("reaction", "system", "request_welcome"):
        return IGNORE, ""
    return UNSUPPORTED, ""


def _dict(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def _list(v: Any) -> list:
    return v if isinstance(v, list) else []

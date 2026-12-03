"""WhatsApp Cloud API sender (Graph API /{phone_number_id}/messages).

The access token is sent only in the Authorization header and never logged.
Tests use tests/fakes.FakeWhatsApp, which records what would have been sent.
"""

import asyncio
import logging
from dataclasses import dataclass
from typing import Protocol

import httpx

from src.config import Settings

log = logging.getLogger("bot.whatsapp")

BODY_MAX = 1024  # interactive body
TEXT_MAX = 4096
TITLE_MAX = 20  # reply button title
MAX_BUTTONS = 3


@dataclass(frozen=True)
class Button:
    id: str  # payload we get back, e.g. "approve:12"
    title: str


class WhatsAppError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(f"WhatsApp API {status}: {detail}")
        self.status = status
        self.detail = detail


class WhatsApp(Protocol):
    async def send_text(self, phone: str, body: str) -> str: ...

    async def send_buttons(
        self, phone: str, body: str, buttons: list[Button]
    ) -> str: ...

    async def mark_read(self, wa_message_id: str) -> None: ...


def _to(phone: str) -> str:
    return phone.removeprefix("+")


def text_payload(phone: str, body: str) -> dict:
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": _to(phone),
        "type": "text",
        "text": {"body": body[:TEXT_MAX], "preview_url": False},
    }


def buttons_payload(phone: str, body: str, buttons: list[Button]) -> dict:
    if not 1 <= len(buttons) <= MAX_BUTTONS:
        raise ValueError("WhatsApp reply messages take 1 to 3 buttons")
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": _to(phone),
        "type": "interactive",
        "interactive": {
            "type": "button",
            "body": {"text": body[:BODY_MAX]},
            "action": {
                "buttons": [
                    {
                        "type": "reply",
                        "reply": {"id": b.id, "title": b.title[:TITLE_MAX]},
                    }
                    for b in buttons
                ]
            },
        },
    }


class CloudWhatsApp:
    def __init__(self, settings: Settings, http: httpx.AsyncClient | None = None):
        self._url = (
            f"{settings.wa_graph_base}/{settings.wa_graph_version}"
            f"/{settings.wa_phone_number_id}/messages"
        )
        self._http = http or httpx.AsyncClient(timeout=15.0)
        self._headers = {
            "Authorization": f"Bearer {settings.wa_access_token.get_secret_value()}"
        }

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _post(self, payload: dict) -> dict:
        try:
            r = await self._http.post(self._url, json=payload, headers=self._headers)
        except httpx.HTTPError as e:
            raise WhatsAppError(0, type(e).__name__) from None
        if r.status_code >= 400:
            # Meta's error object (code, message) holds no secrets of ours.
            try:
                err = r.json().get("error", {})
                detail = f"{err.get('code')} {err.get('message', '')}"[:300]
            except ValueError:
                detail = r.text[:300]
            raise WhatsAppError(r.status_code, detail)
        return r.json()

    async def _send(self, payload: dict) -> str:
        try:
            data = await self._post(payload)
        except WhatsAppError as e:
            if e.status not in (0, 429) and e.status < 500:
                raise
            await asyncio.sleep(1)  # transient: retry once (design 7.12)
            data = await self._post(payload)
        try:
            return data["messages"][0]["id"]
        except (KeyError, IndexError, TypeError):
            raise WhatsAppError(200, "response without a message id") from None

    async def send_text(self, phone: str, body: str) -> str:
        return await self._send(text_payload(phone, body))

    async def send_buttons(self, phone: str, body: str, buttons: list[Button]) -> str:
        return await self._send(buttons_payload(phone, body, buttons))

    async def mark_read(self, wa_message_id: str) -> None:
        """Blue ticks plus the typing indicator while we work (FR-BOT-17)."""
        await self._post(
            {
                "messaging_product": "whatsapp",
                "status": "read",
                "message_id": wa_message_id,
                "typing_indicator": {"type": "text"},
            }
        )

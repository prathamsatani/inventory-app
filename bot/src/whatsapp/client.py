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
ROW_TITLE_MAX = 24  # list rows (design 7.8)
ROW_DESC_MAX = 72
MAX_ROWS = 10
MEDIA_MAX = 5 * 1024 * 1024  # photos sent to the model (design 7.7)


@dataclass(frozen=True)
class Button:
    id: str  # payload we get back, e.g. "approve:12"
    title: str


@dataclass(frozen=True)
class Row:
    id: str
    title: str
    description: str = ""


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

    async def send_list(
        self, phone: str, body: str, button: str, rows: list[Row]
    ) -> str: ...

    async def download_media(self, media_id: str) -> tuple[bytes, str]: ...

    async def send_document(
        self, phone: str, data: bytes, filename: str, mime: str, caption: str = ""
    ) -> str: ...

    async def send_template(
        self, phone: str, name: str, params: list[str], payloads: list[str]
    ) -> str: ...

    async def send_flow(
        self, phone: str, body: str, cta: str, name: str, screen: str, data: dict
    ) -> str: ...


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


def list_payload(phone: str, body: str, button: str, rows: list[Row]) -> dict:
    if not 1 <= len(rows) <= MAX_ROWS:
        raise ValueError("WhatsApp lists take 1 to 10 rows")
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": _to(phone),
        "type": "interactive",
        "interactive": {
            "type": "list",
            "body": {"text": body[:BODY_MAX]},
            "action": {
                "button": button[:TITLE_MAX],
                "sections": [
                    {
                        "rows": [
                            {
                                "id": r.id,
                                "title": r.title[:ROW_TITLE_MAX],
                                **(
                                    {"description": r.description[:ROW_DESC_MAX]}
                                    if r.description
                                    else {}
                                ),
                            }
                            for r in rows
                        ]
                    }
                ],
            },
        },
    }


def flow_payload(
    phone: str, body: str, cta: str, name: str, screen: str, data: dict
) -> dict:
    """A published Flow (src/forms.py), sent by name; the reply's flow_token is the
    name too."""
    action_payload: dict = {"screen": screen}
    if data:
        action_payload["data"] = data
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": _to(phone),
        "type": "interactive",
        "interactive": {
            "type": "flow",
            "body": {"text": body[:BODY_MAX]},
            "action": {
                "name": "flow",
                "parameters": {
                    "flow_message_version": "3",
                    "flow_name": name,
                    "flow_token": name,
                    "flow_cta": cta[:30],
                    "flow_action": "navigate",
                    "flow_action_payload": action_payload,
                },
            },
        },
    }


def template_payload(
    phone: str, name: str, language: str, params: list[str], payloads: list[str]
) -> dict:
    components: list[dict] = []
    if params:
        components.append(
            {
                "type": "body",
                "parameters": [{"type": "text", "text": p} for p in params],
            }
        )
    for i, payload in enumerate(payloads):
        components.append(
            {
                "type": "button",
                "sub_type": "quick_reply",
                "index": str(i),
                "parameters": [{"type": "payload", "payload": payload}],
            }
        )
    return {
        "messaging_product": "whatsapp",
        "to": _to(phone),
        "type": "template",
        "template": {
            "name": name,
            "language": {"code": language},
            "components": components,
        },
    }


class CloudWhatsApp:
    def __init__(self, settings: Settings, http: httpx.AsyncClient | None = None):
        self._base = f"{settings.wa_graph_base}/{settings.wa_graph_version}"
        self._number = f"{self._base}/{settings.wa_phone_number_id}"
        self._url = f"{self._number}/messages"
        self._http = http or httpx.AsyncClient(timeout=15.0)
        self._headers = {
            "Authorization": f"Bearer {settings.wa_access_token.get_secret_value()}"
        }

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _post(self, payload: dict) -> dict:
        return await self._request("POST", self._url, json=payload)

    async def _request(self, method: str, url: str, **kw) -> dict:
        try:
            r = await self._http.request(method, url, headers=self._headers, **kw)
        except httpx.HTTPError as e:
            raise WhatsAppError(0, type(e).__name__) from None
        self._check(r)
        return r.json()

    @staticmethod
    def _check(r: httpx.Response) -> None:
        if r.status_code >= 400:
            # Meta's error object (code, message) holds no secrets of ours.
            try:
                err = r.json().get("error", {})
                detail = f"{err.get('code')} {err.get('message', '')}"[:300]
            except ValueError:
                detail = r.text[:300]
            raise WhatsAppError(r.status_code, detail)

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

    async def send_list(
        self, phone: str, body: str, button: str, rows: list[Row]
    ) -> str:
        return await self._send(list_payload(phone, body, button, rows))

    async def send_template(
        self, phone: str, name: str, params: list[str], payloads: list[str]
    ) -> str:
        from src.whatsapp.templates import LANGUAGE

        return await self._send(
            template_payload(phone, name, LANGUAGE, params, payloads)
        )

    async def send_flow(
        self, phone: str, body: str, cta: str, name: str, screen: str, data: dict
    ) -> str:
        return await self._send(flow_payload(phone, body, cta, name, screen, data))

    async def download_media(self, media_id: str) -> tuple[bytes, str]:
        """A photo the user sent: look up its URL, then fetch it with our token. Kept
        in memory only (design 7.7)."""
        meta = await self._request("GET", f"{self._base}/{media_id}")
        if int(meta.get("file_size") or 0) > MEDIA_MAX:
            raise WhatsAppError(413, "media too large")
        try:
            r = await self._http.get(meta["url"], headers=self._headers)
        except (httpx.HTTPError, KeyError) as e:
            raise WhatsAppError(0, type(e).__name__) from None
        self._check(r)
        if len(r.content) > MEDIA_MAX:
            raise WhatsAppError(413, "media too large")
        return r.content, meta.get("mime_type") or "image/jpeg"

    async def send_document(
        self, phone: str, data: bytes, filename: str, mime: str, caption: str = ""
    ) -> str:
        """Upload a file to Meta, then send it as a document message (design 7.8)."""
        up = await self._request(
            "POST",
            f"{self._number}/media",
            data={"messaging_product": "whatsapp", "type": mime},
            files={"file": (filename, data, mime)},
        )
        document: dict = {"id": up["id"], "filename": filename}
        if caption:
            document["caption"] = caption[:BODY_MAX]
        return await self._send(
            {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": _to(phone),
                "type": "document",
                "document": document,
            }
        )

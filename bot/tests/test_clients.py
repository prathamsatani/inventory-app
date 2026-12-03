"""HTTP clients against httpx.MockTransport: request shapes and error mapping."""

import json

import httpx
import pytest

from src.backend import ApiError, BackendUnavailable, HttpBackend
from src.whatsapp import client as wa_client
from src.whatsapp.client import Button, CloudWhatsApp, WhatsAppError
from tests.conftest import make_settings


def _wa(handler):
    return CloudWhatsApp(
        make_settings(), httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )


def _backend(handler):
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://api/api/v1"
    )
    return HttpBackend(make_settings(), http)


# --- WhatsApp ---


async def test_send_text_shape_and_auth():
    seen = {}

    def handler(req):
        seen["url"], seen["auth"], seen["body"] = (
            str(req.url),
            req.headers["authorization"],
            json.loads(req.content),
        )
        return httpx.Response(200, json={"messages": [{"id": "wamid.X"}]})

    assert await _wa(handler).send_text("+15551234567", "hi") == "wamid.X"
    assert seen["url"] == "https://graph.facebook.com/v23.0/123456789/messages"
    assert seen["auth"] == "Bearer test-access-token"
    assert seen["body"]["to"] == "15551234567"
    assert seen["body"]["text"] == {"body": "hi", "preview_url": False}


async def test_send_buttons_shape():
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"messages": [{"id": "wamid.Y"}]})

    await _wa(handler).send_buttons(
        "+1555", "Pick", [Button("approve:3", "Approve"), Button("deny:3", "D" * 30)]
    )
    inter = seen["body"]["interactive"]
    assert inter["type"] == "button"
    assert inter["body"] == {"text": "Pick"}
    assert inter["action"]["buttons"][0] == {
        "type": "reply",
        "reply": {"id": "approve:3", "title": "Approve"},
    }
    assert len(inter["action"]["buttons"][1]["reply"]["title"]) == 20


def test_more_than_three_buttons_refused():
    with pytest.raises(ValueError):
        wa_client.buttons_payload("+1", "x", [Button(str(i), "t") for i in range(4)])


async def test_client_error_is_not_retried(monkeypatch):
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(
            400, json={"error": {"code": 131030, "message": "not in allowed list"}}
        )

    with pytest.raises(WhatsAppError) as e:
        await _wa(handler).send_text("+1555", "hi")
    assert e.value.status == 400
    assert "131030" in e.value.detail
    assert len(calls) == 1


async def test_server_error_is_retried_once(monkeypatch):
    monkeypatch.setattr(wa_client.asyncio, "sleep", _no_sleep)
    responses = [
        httpx.Response(503),
        httpx.Response(200, json={"messages": [{"id": "wamid.Z"}]}),
    ]
    assert await _wa(lambda req: responses.pop(0)).send_text("+1555", "hi") == "wamid.Z"


async def test_mark_read_sends_typing_indicator():
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"success": True})

    await _wa(handler).mark_read("wamid.IN")
    assert seen["body"] == {
        "messaging_product": "whatsapp",
        "status": "read",
        "message_id": "wamid.IN",
        "typing_indicator": {"type": "text"},
    }


# --- backend ---


async def test_internal_calls_carry_service_key_not_token():
    seen = {}

    def handler(req):
        seen["headers"] = req.headers
        return httpx.Response(
            200,
            json={
                "state": "active",
                "user": {
                    "id": 4,
                    "fname": "Ann",
                    "role": "Admin",
                    "permissions": ["user:approve"],
                },
                "token": "T",
            },
        )

    who = await _backend(handler).identify("+15551234567")
    assert seen["headers"]["x-service-key"] == "k" * 32
    assert "authorization" not in seen["headers"]
    assert (who.state, who.user_id, who.token) == ("active", 4, "T")
    assert who.can("user:approve")


async def test_user_calls_carry_token_not_service_key():
    seen = {}

    def handler(req):
        seen["headers"], seen["path"] = req.headers, req.url.path
        return httpx.Response(200, json={"id": 3, "fname": "P", "lname": "S"})

    await _backend(handler).decide_join("TOKEN", 3, approve=False)
    assert seen["path"] == "/api/v1/users/3/deny"
    assert seen["headers"]["authorization"] == "Bearer TOKEN"
    assert "x-service-key" not in seen["headers"]


async def test_4xx_becomes_api_error_with_envelope():
    def handler(req):
        return httpx.Response(
            409,
            json={
                "error": {
                    "code": "not_pending",
                    "message": "Ann already approved this request.",
                    "status": "active",
                    "decided_by": {"id": 1, "name": "Ann"},
                }
            },
        )

    with pytest.raises(ApiError) as e:
        await _backend(handler).decide_join("T", 3, approve=True)
    assert (e.value.status, e.value.code) == (409, "not_pending")
    assert e.value.error["decided_by"]["id"] == 1


async def test_5xx_and_connection_errors_mean_unavailable():
    with pytest.raises(BackendUnavailable):
        await _backend(lambda req: httpx.Response(502)).identify("+1555")

    def down(req):
        raise httpx.ConnectError("refused")

    with pytest.raises(BackendUnavailable):
        await _backend(down).identify("+1555")


async def test_outbox_result_204():
    seen = {}

    def handler(req):
        seen["path"], seen["body"] = req.url.path, json.loads(req.content)
        return httpx.Response(204)

    await _backend(handler).outbox_result(9, "failed", error="x" * 3000)
    assert seen["path"] == "/api/v1/internal/outbox/9/result"
    assert seen["body"]["status"] == "failed"
    assert len(seen["body"]["error"]) == 2000


async def _no_sleep(_):
    return None

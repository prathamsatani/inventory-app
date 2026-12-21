import asyncio
import json

import boto3
import httpx

import main
from main import create_app
from src.queue import InboundQueue
from src.whatsapp.webhook import (
    BUTTON,
    IGNORE,
    IMAGE,
    TEXT,
    UNSUPPORTED,
    VOICE,
    classify,
    parse,
    phone_from_wa_id,
    valid_signature,
)
from tests.conftest import (
    PHONE_NUMBER_ID,
    make_settings,
    message,
    post_webhook,
    sign,
    webhook,
)

ANN = "+15551110001"


# --- signature (NFR-SEC-9) ---


def test_valid_signature_accepted():
    body = b'{"a":1}'
    assert valid_signature(b"test-app-secret", body, sign(body))


def test_signature_with_other_secret_rejected():
    body = b'{"a":1}'
    assert not valid_signature(b"test-app-secret", body, sign(body, "other"))


def test_missing_or_malformed_signature_rejected():
    assert not valid_signature(b"s", b"{}", None)
    assert not valid_signature(b"s", b"{}", "")
    assert not valid_signature(b"s", b"{}", "md5=abc")


def test_signature_of_tampered_body_rejected():
    assert not valid_signature(b"test-app-secret", b'{"a":2}', sign(b'{"a":1}'))


# --- parsing ---


def test_phone_is_plus_wa_id():
    assert phone_from_wa_id("15551234567") == "+15551234567"


def test_bad_wa_ids_rejected():
    for bad in (
        "+15551234567",
        "0155512345",
        "123",
        "1555123456789012",
        "abc",
        None,
        15551234567,
    ):
        assert phone_from_wa_id(bad) is None


def test_parse_text_message_with_profile_name():
    m = message(ANN, body="hello")
    msgs, statuses = parse(
        _json(webhook([m], names={m["from"]: "Ann Lee"})), PHONE_NUMBER_ID
    )
    assert statuses == []
    assert len(msgs) == 1
    assert msgs[0].phone == ANN
    assert msgs[0].wa_message_id == m["id"]
    assert msgs[0].type == "text"
    assert msgs[0].profile_name == "Ann Lee"


def test_parse_ignores_other_phone_number_ids():
    msgs, _ = parse(
        _json(webhook([message(ANN)], phone_number_id="999")), PHONE_NUMBER_ID
    )
    assert msgs == []


def test_parse_ignores_group_messages():
    m = message(ANN)
    m["group_id"] = "G1"
    assert parse(_json(webhook([m])), PHONE_NUMBER_ID)[0] == []


def test_parse_statuses():
    body = webhook(statuses=[{"id": "wamid.out.1", "status": "delivered"}])
    msgs, statuses = parse(_json(body), PHONE_NUMBER_ID)
    assert msgs == []
    assert [(s.wa_message_id, s.status) for s in statuses] == [
        ("wamid.out.1", "delivered")
    ]


def test_parse_survives_garbage():
    for junk in (
        None,
        [],
        "x",
        {"object": "page"},
        {"object": "whatsapp_business_account", "entry": [None, {"changes": "x"}]},
    ):
        assert parse(junk, PHONE_NUMBER_ID) == ([], [])


def test_classify_every_type():
    assert classify({"type": "text", "text": {"body": "hi"}}) == (TEXT, "hi")
    assert classify({"type": "text", "text": {"body": "  "}}) == (IGNORE, "")
    assert classify(message(ANN, "button_reply", payload="approve:3")) == (
        BUTTON,
        "approve:3",
    )
    assert classify(
        {"type": "interactive", "interactive": {"list_reply": {"id": "pick:1"}}}
    ) == (BUTTON, "pick:1")
    assert classify({"type": "button", "button": {"payload": "deny:4"}}) == (
        BUTTON,
        "deny:4",
    )
    assert classify({"type": "image", "image": {"id": "M", "caption": "this"}}) == (
        IMAGE,
        "this",
    )
    assert classify({"type": "audio", "audio": {"voice": True}}) == (VOICE, "")
    assert classify({"type": "reaction"}) == (IGNORE, "")
    for t in ("video", "document", "sticker", "location", "contacts", "unsupported"):
        assert classify({"type": t}) == (UNSUPPORTED, "")


# --- endpoints ---


async def test_verification_handshake(app_client):
    r = await app_client.get(
        "/wa/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "test-verify-token",
            "hub.challenge": "12345",
        },
    )
    assert r.status_code == 200
    assert r.text == "12345"


async def test_verification_with_wrong_token_refused(app_client):
    r = await app_client.get(
        "/wa/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "nope",
            "hub.challenge": "1",
        },
    )
    assert r.status_code == 403


async def test_post_with_bad_signature_is_401_and_stores_nothing(app_client, deps):
    r = await post_webhook(
        app_client, webhook([message(ANN)]), signature=sign(b"other")
    )
    assert r.status_code == 401
    assert await _count(deps) == 0


async def test_post_without_signature_is_401(app_client, deps):
    r = await post_webhook(app_client, webhook([message(ANN)]), signature=None)
    assert r.status_code == 401


async def test_post_stores_message_and_opens_window(app_client, deps):
    m = message(ANN, body="hello")
    r = await post_webhook(app_client, webhook([m]))
    assert r.status_code == 200
    row = deps.store.inbound(m["id"])
    assert row["phone"] == ANN
    assert row["payload"]["message"]["text"]["body"] == "hello"
    assert deps.store.contact(ANN)["last_inbound_at"] is not None
    assert deps.wa.read == [m["id"]]  # handled in the background (no queue)


async def test_redelivery_is_stored_once(app_client, deps):
    body = webhook([message(ANN)])
    for _ in range(3):
        assert (await post_webhook(app_client, body)).status_code == 200
    assert await _count(deps) == 1


async def test_window_starts_at_message_time_not_redelivery_time(app_client, deps):
    old = message(ANN, ts=1_700_000_000)
    await post_webhook(app_client, webhook([old]))
    assert deps.store.contact(ANN)["last_inbound_at"] == 1_700_000_000
    await post_webhook(app_client, webhook([message(ANN, ts=1_700_000_500)]))
    await post_webhook(
        app_client, webhook([old])
    )  # late redelivery doesn't move it back
    assert deps.store.contact(ANN)["last_inbound_at"] == 1_700_000_500


async def test_delivery_receipts_are_forwarded(app_client, deps):
    body = webhook(
        statuses=[
            {"id": "wamid.out.1", "status": "delivered"},
            {"id": "wamid.out.2", "status": "sent"},  # not a receipt the outbox tracks
            {"id": "wamid.out.3", "status": "read"},
        ]
    )
    assert (await post_webhook(app_client, body)).status_code == 200
    assert deps.backend.receipts == [
        ("wamid.out.1", "delivered"),
        ("wamid.out.3", "read"),
    ]


async def test_slow_backend_does_not_hold_up_the_webhook(app_client, deps, monkeypatch):
    async def hang(*_):
        await asyncio.sleep(60)

    monkeypatch.setattr(main, "RECEIPT_SECONDS", 0.01)
    monkeypatch.setattr(deps.backend, "outbox_status", hang)
    body = webhook(statuses=[{"id": "wamid.out.1", "status": "delivered"}])
    assert (await post_webhook(app_client, body)).status_code == 200


async def test_healthz(app_client):
    r = await app_client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def _json(b: bytes):
    import json

    return json.loads(b)


async def _count(deps) -> int:
    items = deps.store.table.scan()["Items"]
    return sum(i["pk"].startswith("INBOUND#") for i in items)


async def test_with_a_queue_messages_go_to_sqs_fifo_grouped_by_phone(deps):
    sqs = boto3.client("sqs")
    url = sqs.create_queue(QueueName="inbound.fifo", Attributes={"FifoQueue": "true"})[
        "QueueUrl"
    ]
    app = create_app(
        make_settings(inbound_queue_url=url), wa=deps.wa, backend=deps.backend
    )
    m = message(ANN, body="hello")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://bot") as c:
        for _ in range(2):  # a redelivery is not queued again
            assert (await post_webhook(c, webhook([m]))).status_code == 200
    out = sqs.receive_message(
        QueueUrl=url, MaxNumberOfMessages=10, AttributeNames=["MessageGroupId"]
    )["Messages"]
    assert len(out) == 1
    assert out[0]["Attributes"]["MessageGroupId"] == ANN
    assert json.loads(out[0]["Body"])["wa_message_id"] == m["id"]
    assert deps.wa.sent == []  # the processor Lambda handles it, not the webhook


async def test_a_message_that_failed_to_queue_is_queued_on_redelivery(
    deps, monkeypatch
):
    sqs = boto3.client("sqs")
    url = sqs.create_queue(QueueName="retry.fifo", Attributes={"FifoQueue": "true"})[
        "QueueUrl"
    ]
    app = create_app(
        make_settings(inbound_queue_url=url), wa=deps.wa, backend=deps.backend
    )
    real = InboundQueue.send

    def fail_once(self, msg):
        monkeypatch.setattr(InboundQueue, "send", real)
        raise RuntimeError("SQS unavailable")

    monkeypatch.setattr(InboundQueue, "send", fail_once)
    m = message(ANN, body="hello")
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://bot") as c:
        assert (await post_webhook(c, webhook([m]))).status_code == 500
        assert (await post_webhook(c, webhook([m]))).status_code == 200
    out = sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10)["Messages"]
    assert [json.loads(o["Body"])["wa_message_id"] for o in out] == [m["id"]]

"""Bot test harness: DynamoDB and SQS mocked in memory by moto (a fresh table per
test), FakeWhatsApp and FakeBackend. Nothing here reads bot/.env.

- `deps`: Deps wired to the fakes and the mocked table.
- `app_client`: httpx client for the FastAPI app (workers off, no queue: messages
  are handled in the background as in local development).
- `webhook(...)`: build a signed webhook POST body.
- `receive(...)`: store a message as the webhook would and handle it, as the queue
  processor would.
"""

import hashlib
import hmac
import json
import os
import time

os.environ.update(
    AWS_ACCESS_KEY_ID="testing",
    AWS_SECRET_ACCESS_KEY="testing",
    AWS_DEFAULT_REGION="us-east-1",
)
for var in ("DYNAMODB_ENDPOINT", "SQS_ENDPOINT", "INBOUND_QUEUE_URL"):
    os.environ.pop(var, None)

import httpx
import pytest
from moto import mock_aws

from main import create_app
from src.config import Settings
from src.inbound import Deps, handle
from src.store import Store
from tests.fakes import FakeBackend, FakeLLM, FakeWhatsApp

APP_SECRET = "test-app-secret"
PHONE_NUMBER_ID = "123456789"
TABLE = "bot-test"


def make_settings(**over) -> Settings:
    values = {
        "bot_service_key": "k" * 32,
        "bot_table": TABLE,
        "wa_phone_number_id": PHONE_NUMBER_ID,
        "wa_app_secret": APP_SECRET,
        "wa_access_token": "test-access-token",
        "wa_verify_token": "test-verify-token",
        "run_workers": False,
    }
    values.update(over)
    return Settings(_env_file=None, **values)


@pytest.fixture
def aws():
    with mock_aws():
        yield


@pytest.fixture
def deps(aws):
    store = Store(TABLE)
    store.create_table()
    return Deps(
        settings=make_settings(),
        store=store,
        wa=FakeWhatsApp(),
        backend=FakeBackend(),
        llm=FakeLLM(),
    )


@pytest.fixture
def worker(deps):
    """Kept so tests read as before: the queue processor is just handle()."""
    return


@pytest.fixture
async def app_client(deps):
    app = create_app(deps.settings, wa=deps.wa, backend=deps.backend, llm=deps.llm)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://bot") as c:
            c.app = app
            yield c


_seq = iter(range(1, 10**9))


def message(phone: str, kind: str = "text", ts: int | None = None, **content) -> dict:
    """A Meta message object from `phone` ("+1555…")."""
    m = {
        "from": phone.removeprefix("+"),
        "id": f"wamid.in.{next(_seq)}",
        "timestamp": str(ts or int(time.time())),
        "type": kind,
    }
    if kind == "text":
        m["text"] = {"body": content.get("body", "hi")}
    elif kind == "button_reply":
        m["type"] = "interactive"
        m["interactive"] = {
            "type": "button_reply",
            "button_reply": {
                "id": content["payload"],
                "title": content.get("title", "x"),
            },
        }
    elif kind == "form":  # a submitted WhatsApp form
        m["type"] = "interactive"
        m["interactive"] = {
            "type": "nfm_reply",
            "nfm_reply": {
                "name": "flow",
                "body": "Sent",
                "response_json": json.dumps(
                    {"flow_token": content["form"], **content["answers"]}
                ),
            },
        }
    else:
        m[kind] = content
    return m


def webhook(messages=(), statuses=(), names=None, phone_number_id=PHONE_NUMBER_ID):
    names = names or {}
    value = {
        "messaging_product": "whatsapp",
        "metadata": {
            "display_phone_number": "15550000000",
            "phone_number_id": phone_number_id,
        },
        "contacts": [
            {"wa_id": m["from"], "profile": {"name": names.get(m["from"], "")}}
            for m in messages
        ],
        "messages": list(messages),
    }
    if statuses:
        value["statuses"] = list(statuses)
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{"id": "WABA", "changes": [{"field": "messages", "value": value}]}],
    }
    return json.dumps(payload).encode()


def sign(body: bytes, secret: str = APP_SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def post_webhook(client, body: bytes, signature: str | None = "auto"):
    headers = {"content-type": "application/json"}
    if signature == "auto":
        signature = sign(body)
    if signature:
        headers["x-hub-signature-256"] = signature
    return await client.post("/wa/webhook", content=body, headers=headers)


async def receive(
    deps, worker, phone: str, kind: str = "text", profile_name=None, **content
):
    """Store one inbound message as the webhook would, then handle it."""
    m = message(phone, kind, **content)
    msg = {
        "wa_message_id": m["id"],
        "phone": phone,
        "type": m["type"],
        "payload": {"message": m, "profile_name": profile_name},
    }
    deps.store.save_inbound(msg)
    deps.store.touch_contact(phone, int(time.time()))
    await handle(deps, msg)
    return m


async def say(deps, worker, phone, body, **kw):
    """Send a text, return the bot's replies to it."""
    before = len(deps.wa.sent)
    await receive(deps, worker, phone, body=body, **kw)
    return [s for s in deps.wa.sent[before:] if s.phone == phone]


async def submit(deps, worker, phone, form, **answers):
    """Submit a form, return the bot's replies to it."""
    before = len(deps.wa.sent)
    await receive(deps, worker, phone, "form", form=form, answers=answers)
    return [s for s in deps.wa.sent[before:] if s.phone == phone]


async def tap(deps, worker, phone, payload):
    before = len(deps.wa.sent)
    await receive(deps, worker, phone, "button_reply", payload=payload)
    return [s for s in deps.wa.sent[before:] if s.phone == phone]

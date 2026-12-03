"""Bot test harness: a real Postgres test database (schema bot, migrated once per
session), FakeWhatsApp and FakeBackend. Nothing here reads bot/.env.

- TEST_PG_URL / BOT_TEST_DB pick the server and database (default bot_test).
- `deps`: Deps wired to the fakes; tables are truncated before each test.
- `app_client`: httpx client for the FastAPI app (workers off).
- `webhook(...)`: build a signed webhook POST body.
"""

import hashlib
import hmac
import json
import os
import pathlib
import time

BASE_URL = os.environ.get("TEST_PG_URL", "postgresql+psycopg://postgres@localhost:5432")
TEST_DB = os.environ.get("BOT_TEST_DB", "bot_test")
DB_URL = f"{BASE_URL}/{TEST_DB}"
os.environ["BOT_DATABASE_URL"] = DB_URL  # read by alembic/env.py

import httpx
import pytest
from alembic.config import Config
from sqlalchemy import create_engine, text

from alembic import command
from main import create_app
from src.config import Settings
from src.db import make_engine, make_sessionmaker
from src.inbound import Deps, InboundWorker
from tests.fakes import FakeBackend, FakeWhatsApp

APP_SECRET = "test-app-secret"
PHONE_NUMBER_ID = "123456789"
ROOT = pathlib.Path(__file__).parent.parent


def make_settings(**over) -> Settings:
    values = {
        "bot_service_key": "k" * 32,
        "bot_database_url": DB_URL,
        "wa_phone_number_id": PHONE_NUMBER_ID,
        "wa_app_secret": APP_SECRET,
        "wa_access_token": "test-access-token",
        "wa_verify_token": "test-verify-token",
        "run_workers": False,
    }
    values.update(over)
    return Settings(_env_file=None, **values)


@pytest.fixture(scope="session")
def _test_db():
    admin = create_engine(f"{BASE_URL}/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{TEST_DB}"'))
    admin.dispose()
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")


@pytest.fixture(scope="session")
async def engine(_test_db):
    eng = make_engine(DB_URL)
    yield eng
    await eng.dispose()


@pytest.fixture
async def deps(engine):
    async with engine.begin() as conn:
        await conn.execute(
            text("TRUNCATE bot.inbound_messages, bot.contacts, bot.onboarding")
        )
    return Deps(
        settings=make_settings(),
        engine=engine,
        sessions=make_sessionmaker(engine),
        wa=FakeWhatsApp(),
        backend=FakeBackend(),
    )


@pytest.fixture
def worker(deps):
    return InboundWorker(deps)


@pytest.fixture
async def app_client(deps):
    app = create_app(deps.settings, wa=deps.wa, backend=deps.backend)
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
    """Store one inbound message as the webhook would, then let the worker run."""
    from datetime import UTC, datetime

    from sqlalchemy.dialects.postgresql import insert

    from src.models import Contact, InboundMessage

    m = message(phone, kind, **content)
    async with deps.sessions() as db:
        await db.execute(
            insert(InboundMessage).values(
                wa_message_id=m["id"],
                phone=phone,
                type=m["type"],
                payload={"message": m, "profile_name": profile_name},
            )
        )
        await db.execute(
            insert(Contact)
            .values(phone=phone, last_inbound_at=datetime.now(UTC))
            .on_conflict_do_update(
                index_elements=["phone"], set_={"last_inbound_at": datetime.now(UTC)}
            )
        )
        await db.commit()
    await worker.run_once(wait=True)
    return m


async def say(deps, worker, phone, body, **kw):
    """Send a text, return the bot's replies to it."""
    before = len(deps.wa.sent)
    await receive(deps, worker, phone, body=body, **kw)
    return [s for s in deps.wa.sent[before:] if s.phone == phone]


async def tap(deps, worker, phone, payload):
    before = len(deps.wa.sent)
    await receive(deps, worker, phone, "button_reply", payload=payload)
    return [s for s in deps.wa.sent[before:] if s.phone == phone]

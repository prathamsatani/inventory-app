"""Bot service: WhatsApp webhook, /healthz, and the background workers (design 7.1).

Run: uv run uvicorn main:app --port 8100
"""

import asyncio
import contextlib
import hmac
import json
import logging
from datetime import UTC, datetime

from fastapi import BackgroundTasks, FastAPI, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import func, text
from sqlalchemy.dialects.postgresql import insert

from src.backend import ApiError, Backend, BackendUnavailable, HttpBackend
from src.config import Settings
from src.db import make_engine, make_sessionmaker
from src.inbound import Deps, InboundWorker
from src.models import Contact, InboundMessage
from src.outbound import Dispatcher
from src.whatsapp.client import CloudWhatsApp, WhatsApp
from src.whatsapp.webhook import StatusUpdate, parse, valid_signature

log = logging.getLogger("bot")

MAX_BODY = 1_000_000  # webhook payloads are a few KB; media comes by id
RECEIPTS = ("delivered", "read", "failed")


def _sent_at(message: dict) -> datetime | None:
    """Meta's unix timestamp: the 24-hour window starts when the user wrote."""
    try:
        return datetime.fromtimestamp(int(message["timestamp"]), UTC)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


def create_app(
    settings: Settings | None = None,
    wa: WhatsApp | None = None,
    backend: Backend | None = None,
) -> FastAPI:
    settings = settings or Settings()
    engine = make_engine(settings.bot_database_url)
    deps = Deps(
        settings=settings,
        engine=engine,
        sessions=make_sessionmaker(engine),
        wa=wa or CloudWhatsApp(settings),
        backend=backend or HttpBackend(settings),
    )
    worker = InboundWorker(deps)
    dispatcher = Dispatcher(deps)
    secret = settings.wa_app_secret.get_secret_value().encode()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks = []
        if settings.run_workers:
            tasks = [
                asyncio.create_task(worker.run(), name="inbound"),
                asyncio.create_task(dispatcher.run(), name="outbound"),
            ]
        yield
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for client in (deps.wa, deps.backend):
            if hasattr(client, "aclose"):
                await client.aclose()
        await engine.dispose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.deps, app.state.worker, app.state.dispatcher = deps, worker, dispatcher

    @app.get("/wa/webhook")
    async def verify(request: Request):
        """Meta's subscription handshake."""
        q = request.query_params
        token = q.get("hub.verify_token") or ""
        expected = settings.wa_verify_token.get_secret_value()
        if q.get("hub.mode") == "subscribe" and hmac.compare_digest(
            token.encode(), expected.encode()
        ):
            return PlainTextResponse(q.get("hub.challenge", ""))
        return Response(status_code=403)

    @app.post("/wa/webhook")
    async def receive(request: Request, background: BackgroundTasks):
        body = await request.body()
        if len(body) > MAX_BODY:
            return Response(status_code=413)
        if not valid_signature(
            secret, body, request.headers.get("x-hub-signature-256")
        ):
            log.warning("webhook with a bad or missing signature rejected")
            return Response(status_code=401)
        try:
            payload = json.loads(body)
        except ValueError:
            return Response(status_code=400)
        messages, statuses = parse(payload, settings.wa_phone_number_id)
        if messages:
            async with deps.sessions() as db:
                for m in messages:
                    # Redeliveries hit the primary key and are ignored (FR-BOT-14).
                    await db.execute(
                        insert(InboundMessage)
                        .values(
                            wa_message_id=m.wa_message_id,
                            phone=m.phone,
                            type=m.type,
                            payload={
                                "message": m.message,
                                "profile_name": m.profile_name,
                            },
                        )
                        .on_conflict_do_nothing(index_elements=["wa_message_id"])
                    )
                    at = min(
                        _sent_at(m.message) or datetime.now(UTC), datetime.now(UTC)
                    )
                    stmt = insert(Contact).values(phone=m.phone, last_inbound_at=at)
                    await db.execute(
                        stmt.on_conflict_do_update(
                            index_elements=["phone"],
                            set_={
                                "last_inbound_at": func.greatest(
                                    Contact.last_inbound_at,
                                    stmt.excluded.last_inbound_at,
                                )
                            },
                        )
                    )
                await db.commit()
            worker.wake.set()
        receipts = [s for s in statuses if s.status in RECEIPTS]
        if receipts:
            background.add_task(_forward_receipts, deps.backend, receipts)
        return JSONResponse({"ok": True})

    @app.get("/healthz")
    async def healthz():
        try:
            async with engine.connect() as conn:
                # Also proves the migrations ran (schema bot is in place).
                await conn.execute(text("SELECT 1 FROM bot.inbound_messages LIMIT 0"))
        except Exception:  # noqa: BLE001 - any failure means unhealthy
            return JSONResponse({"status": "db_unavailable"}, status_code=503)
        return {"status": "ok"}

    return app


async def _forward_receipts(backend: Backend, receipts: list[StatusUpdate]) -> None:
    for s in receipts:
        try:
            await backend.outbox_status(s.wa_message_id, s.status)
        except (ApiError, BackendUnavailable) as e:
            log.warning("delivery receipt not recorded: %s", e)


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # httpx logs full request URLs at INFO; keep them out.
    logging.getLogger("httpx").setLevel(logging.WARNING)


def __getattr__(name: str):
    # `uvicorn main:app` builds the app on first access, so importing this module
    # (tests) doesn't need a configured environment.
    if name == "app":
        _configure_logging()
        app = create_app()
        globals()["app"] = app
        return app
    raise AttributeError(name)

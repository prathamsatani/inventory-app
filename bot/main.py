"""Bot service: WhatsApp webhook and /healthz (design 7.1).

On AWS this app runs in the webhook Lambda (Lambda Web Adapter); src/lambdas.py holds
the queue processor and the outbox dispatcher. Locally:
    uv run uvicorn main:app --port 8100
handles messages and polls the outbox in this process.
"""

import asyncio
import contextlib
import hmac
import json
import logging
from datetime import UTC, datetime

from fastapi import BackgroundTasks, FastAPI, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse

from src.agent.llm import LLM, Gemini
from src.backend import ApiError, Backend, BackendUnavailable, HttpBackend
from src.config import Settings
from src.inbound import Deps, handle
from src.outbound import Dispatcher
from src.queue import InboundQueue
from src.store import Store
from src.whatsapp.client import CloudWhatsApp, WhatsApp
from src.whatsapp.webhook import StatusUpdate, parse, valid_signature

log = logging.getLogger("bot")

MAX_BODY = 1_000_000  # webhook payloads are a few KB; media comes by id
RECEIPTS = ("delivered", "read", "failed")
RECEIPT_SECONDS = 5  # well under the webhook Lambda's 10 s timeout


def _sent_at(message: dict) -> int | None:
    """Meta's unix timestamp: the 24-hour window starts when the user wrote."""
    try:
        return int(message["timestamp"])
    except (KeyError, TypeError, ValueError):
        return None


def create_app(
    settings: Settings | None = None,
    wa: WhatsApp | None = None,
    backend: Backend | None = None,
    llm: LLM | None = None,
) -> FastAPI:
    settings = settings or Settings()
    store = Store(settings.bot_table, settings.dynamodb_endpoint)
    deps = Deps(
        settings=settings,
        store=store,
        wa=wa or CloudWhatsApp(settings),
        backend=backend or HttpBackend(settings),
        llm=llm
        if llm is not None
        else (Gemini(settings, store) if settings.gemini_api_key else None),
    )
    queue = (
        InboundQueue(settings.inbound_queue_url) if settings.inbound_queue_url else None
    )
    dispatcher = Dispatcher(deps)
    secret = settings.wa_app_secret.get_secret_value().encode()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks = []
        if settings.run_workers:
            tasks = [asyncio.create_task(dispatcher.run(), name="outbound")]
        yield
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for client in (deps.wa, deps.backend):
            if hasattr(client, "aclose"):
                await client.aclose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.deps, app.state.dispatcher = deps, dispatcher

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
        now = int(datetime.now(UTC).timestamp())
        for m in messages:
            msg = {
                "wa_message_id": m.wa_message_id,
                "phone": m.phone,
                "type": m.type,
                "payload": {"message": m.message, "profile_name": m.profile_name},
            }
            # Stored before we answer 200; redeliveries are ignored (FR-BOT-14).
            new = deps.store.save_inbound(msg)
            deps.store.touch_contact(m.phone, min(_sent_at(m.message) or now, now))
            if not new:
                continue
            if queue:
                try:
                    queue.send(msg)
                except Exception:
                    deps.store.forget_inbound(m.wa_message_id)  # let Meta's retry in
                    raise
            else:
                background.add_task(handle, deps, msg)
        receipts = [s for s in statuses if s.status in RECEIPTS]
        if receipts:
            # Inline: a background task may never run once Lambda has answered.
            await _forward_receipts(deps.backend, receipts)
        return JSONResponse({"ok": True})

    @app.get("/healthz")
    async def healthz():
        try:
            deps.store.ping()
        except Exception:  # noqa: BLE001 - any failure means unhealthy
            return JSONResponse({"status": "db_unavailable"}, status_code=503)
        return {"status": "ok"}

    return app


async def _forward_receipts(backend: Backend, receipts: list[StatusUpdate]) -> None:
    async def one(s: StatusUpdate) -> None:
        try:
            await backend.outbox_status(s.wa_message_id, s.status)
        except (ApiError, BackendUnavailable) as e:
            log.warning("delivery receipt not recorded: %s", e)

    try:
        await asyncio.wait_for(
            asyncio.gather(*(one(s) for s in receipts)), RECEIPT_SECONDS
        )
    except TimeoutError:
        log.warning("delivery receipts not recorded: backend too slow")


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

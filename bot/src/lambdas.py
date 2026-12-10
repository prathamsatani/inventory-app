"""Lambda entry points besides the webhook (template.yaml).

- process: SQS FIFO -> one inbound message per record (batch size 1).
- dispatch: DynamoDB stream (new notifications) and a 1-minute schedule -> send the
  outbox. The stream event itself is ignored; the outbox claim is the source of truth.
"""

import asyncio
import json
import logging

from src.agent.llm import Gemini
from src.backend import HttpBackend
from src.config import Settings
from src.inbound import Deps, handle
from src.outbound import Dispatcher
from src.store import Store
from src.whatsapp.client import CloudWhatsApp

logging.getLogger().setLevel(logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs full URLs at INFO

# One event loop per container, so the HTTP clients are reused between invocations.
_loop = asyncio.new_event_loop()
_deps: Deps | None = None


def _get_deps() -> Deps:
    global _deps
    if _deps is None:
        s = Settings()
        store = Store(s.bot_table, s.dynamodb_endpoint)
        _deps = Deps(
            settings=s,
            store=store,
            wa=CloudWhatsApp(s),
            backend=HttpBackend(s),
            llm=Gemini(s, store) if s.gemini_api_key else None,
        )
    return _deps


def process(event, context) -> dict:
    """Raising (BackendUnavailable) leaves the message on the queue for a retry."""
    deps = _get_deps()
    for record in event["Records"]:
        _loop.run_until_complete(handle(deps, json.loads(record["body"])))
    return {}


def dispatch(event, context) -> dict:
    return {"sent": _loop.run_until_complete(Dispatcher(_get_deps()).drain())}

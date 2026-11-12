import json
import logging
import time
import uuid

from fastapi import FastAPI, Request
from sqlalchemy import text

from src import errors
from src.config import settings
from src.database import engine

logging.basicConfig(level=logging.INFO, format="%(message)s")
access_log = logging.getLogger("api.access")

app = FastAPI(
    title="Inventory API",
    docs_url=None if settings.is_prod else "/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)
errors.install(app)
# Module routers mount here under /api/v1 as they are built (M1+).


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = uuid.uuid4().hex
    start = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    # Never log bodies, cookies or auth headers.
    access_log.info(
        json.dumps(
            {
                "request_id": request_id,
                "user_id": getattr(request.state, "user_id", None),
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "ms": round((time.perf_counter() - start) * 1000, 1),
            }
        )
    )
    return response


@app.get("/healthz", include_in_schema=False)
def healthz():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}

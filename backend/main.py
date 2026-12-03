import json
import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from src import errors
from src.analytics.router import router as analytics_router
from src.audit.router import router as audit_router
from src.auth import security
from src.auth.router import router as auth_router
from src.carts.router import router as carts_router
from src.config import settings
from src.database import engine
from src.internal.router import router as internal_router
from src.notifications.router import router as notifications_router
from src.products.router import router as products_router
from src.users.router import router as users_router

logging.basicConfig(level=logging.INFO, format="%(message)s")
access_log = logging.getLogger("api.access")

app = FastAPI(
    title="Inventory API",
    docs_url=None if settings.is_prod else "/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)
errors.install(app)
for r in (
    auth_router,
    users_router,
    products_router,
    carts_router,
    notifications_router,
    analytics_router,
    audit_router,
    internal_router,
):
    app.include_router(r, prefix="/api/v1")


@app.middleware("http")
async def origin_check(request: Request, call_next):
    # CSRF (design 10): a browser always sends Origin on cross-site writes; reject any
    # that isn't the frontend. No Origin (server-side, CLI, tests) passes.
    origin = request.headers.get("origin")
    if (
        origin
        and request.method in ("POST", "PUT", "PATCH", "DELETE")
        and request.url.path.startswith("/api/")
        and origin.rstrip("/") != settings.frontend_url
    ):
        return JSONResponse(
            errors._body("forbidden", "Cross-origin request rejected."), 403
        )
    return await call_next(request)


# Registered after origin_check, so it runs outermost and logs rejected requests too.
@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.state.request_id = uuid.uuid4().hex
    start = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    renewed = getattr(request.state, "renewed_token", None)
    # Routes that set or clear the session themselves (login, logout) win.
    if renewed and not any(
        c.startswith(f"{security.COOKIE}=")
        for c in response.headers.getlist("set-cookie")
    ):
        security.set_token_cookie(response, renewed)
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

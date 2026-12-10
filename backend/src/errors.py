"""One JSON error shape for every response (SRS 5.2):
{"error": {"code": ..., "message": ..., "fields": ...}}

Routes keep raising HTTPException. For a specific code, pass a dict detail:
    raise HTTPException(status.HTTP_409_CONFLICT, {"code": "cart_closed", "message": "..."})
Any other keys in the dict are added to the error object (e.g. not_pending's decided_by).
"""

import logging
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from src.db import Conflict, GuardViolation

log = logging.getLogger("api.error")


def _body(code: str, message: str, fields: dict | None = None, **extra) -> dict:
    return {"error": {"code": code, "message": message, "fields": fields, **extra}}


async def _http_error(request: Request, exc: HTTPException) -> JSONResponse:
    extra = {}
    if isinstance(exc.detail, dict):
        extra = dict(exc.detail)
        code, message = extra.pop("code"), extra.pop("message")
        extra.pop("fields", None)
    else:
        code = HTTPStatus(exc.status_code).phrase.lower().replace(" ", "_")
        message = str(exc.detail)
    return JSONResponse(
        _body(code, message, **extra), exc.status_code, headers=exc.headers
    )


async def _validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    # loc is ("body" | "query" | "path", field, ...); drop the source prefix.
    fields = {".".join(map(str, e["loc"][1:])): e["msg"] for e in exc.errors()}
    return JSONResponse(_body("validation_error", "Invalid request.", fields), 422)


async def _cart_closed(request: Request, exc: GuardViolation) -> JSONResponse:
    # A write to a cart line whose cart is no longer open (design 6.10).
    return JSONResponse(
        _body("cart_closed", "This cart is no longer open for changes."), 409
    )


async def _conflict(request: Request, exc: Conflict) -> JSONResponse:
    # Someone changed the same item between our read and our write.
    return JSONResponse(
        _body("conflict", "Someone else changed this at the same time. Try again."),
        409,
    )


async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
    log.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(_body("internal_error", "Something went wrong."), 500)


def install(app: FastAPI) -> None:
    app.add_exception_handler(HTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(GuardViolation, _cart_closed)
    app.add_exception_handler(Conflict, _conflict)
    app.add_exception_handler(Exception, _unhandled)

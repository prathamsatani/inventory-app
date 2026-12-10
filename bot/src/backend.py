"""Typed client for the backend's REST API and /internal (backend/API.md).

Internal calls carry X-Service-Key; user calls carry the member's 10-minute bot
token, so the backend applies exactly that member's permissions (AD-11).
"""

from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from src.config import Settings


class BackendUnavailable(Exception):
    """Connection error, timeout or 5xx: nothing was decided, try again later."""


class ApiError(Exception):
    """A 4xx with the backend's error envelope."""

    def __init__(self, status: int, error: dict[str, Any]):
        super().__init__(f"{status} {error.get('code')}")
        self.status = status
        self.code: str | None = error.get("code")
        self.message: str = error.get("message") or ""
        self.error = error


@dataclass(frozen=True)
class Identity:
    state: str  # unknown | pending | active | denied | deactivated
    user_id: int | None = None
    fname: str | None = None
    role: str | None = None
    permissions: frozenset[str] = field(default_factory=frozenset)
    token: str | None = None

    def can(self, permission: str) -> bool:
        return permission in self.permissions


class Backend(Protocol):
    async def identify(self, phone: str) -> Identity: ...

    async def join(self, phone: str, fname: str, lname: str) -> int: ...

    async def outbox_claim(self, limit: int) -> list[dict[str, Any]]: ...

    async def outbox_result(
        self,
        notification_id: int,
        status: str,
        wa_message_id: str | None = None,
        error: str | None = None,
    ) -> None: ...

    async def outbox_status(self, wa_message_id: str, status: str) -> None: ...

    async def decide_join(self, token: str, user_id: int, approve: bool) -> dict: ...

    async def join_requests(self, token: str, limit: int = 10) -> list[dict]: ...

    async def call(
        self, method: str, path: str, *, token: str | None = None, **kw
    ) -> Any: ...


class HttpBackend:
    def __init__(self, settings: Settings, http: httpx.AsyncClient | None = None):
        # On AWS the bot calls the API's Function URL directly, which only answers
        # requests carrying the origin secret (CloudFront adds it for browsers).
        origin = (
            settings.origin_verify.get_secret_value()
            if settings.origin_verify
            else None
        )
        self._http = http or httpx.AsyncClient(
            base_url=f"{settings.api_origin}/api/v1",
            timeout=settings.api_timeout_seconds,
            headers={"X-Origin-Verify": origin} if origin else None,
        )
        self._service = {"X-Service-Key": settings.bot_service_key.get_secret_value()}

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _call(
        self, method: str, path: str, *, token: str | None = None, **kw
    ) -> Any:
        headers = {"Authorization": f"Bearer {token}"} if token else self._service
        try:
            r = await self._http.request(method, path, headers=headers, **kw)
        except httpx.HTTPError as e:
            raise BackendUnavailable(type(e).__name__) from None
        if r.status_code >= 500:
            raise BackendUnavailable(f"HTTP {r.status_code}")
        if r.status_code >= 400:
            try:
                error = r.json().get("error") or {}
            except ValueError:
                error = {}
            raise ApiError(r.status_code, error if isinstance(error, dict) else {})
        if r.status_code == 204 or not r.content:
            return None
        if not r.headers.get("content-type", "").startswith("application/json"):
            return r.content  # e.g. summary.csv
        return r.json()

    async def call(
        self, method: str, path: str, *, token: str | None = None, **kw
    ) -> Any:
        """Any REST call with a member's bot token (the agent's tools)."""
        return await self._call(method, path, token=token, **kw)

    async def identify(self, phone: str) -> Identity:
        d = await self._call("POST", "/internal/identify", json={"phone": phone})
        user = d.get("user") or {}
        return Identity(
            state=d["state"],
            user_id=user.get("id"),
            fname=user.get("fname"),
            role=user.get("role"),
            permissions=frozenset(user.get("permissions") or ()),
            token=d.get("token"),
        )

    async def join(self, phone: str, fname: str, lname: str) -> int:
        d = await self._call(
            "POST",
            "/internal/join",
            json={"phone": phone, "fname": fname, "lname": lname},
        )
        return d["user_id"]

    async def outbox_claim(self, limit: int) -> list[dict[str, Any]]:
        return await self._call("POST", "/internal/outbox/claim", json={"limit": limit})

    async def outbox_result(
        self,
        notification_id: int,
        status: str,
        wa_message_id: str | None = None,
        error: str | None = None,
    ) -> None:
        body: dict[str, Any] = {"status": status}
        if wa_message_id:
            body["wa_message_id"] = wa_message_id
        if error:
            body["error"] = error[:2000]
        await self._call(
            "POST", f"/internal/outbox/{notification_id}/result", json=body
        )

    async def outbox_status(self, wa_message_id: str, status: str) -> None:
        await self._call(
            "POST",
            "/internal/outbox/status",
            json={"wa_message_id": wa_message_id, "status": status},
        )

    async def decide_join(self, token: str, user_id: int, approve: bool) -> dict:
        action = "approve" if approve else "deny"
        return await self._call("POST", f"/users/{user_id}/{action}", token=token)

    async def join_requests(self, token: str, limit: int = 10) -> list[dict]:
        d = await self._call(
            "GET",
            "/users/join-requests",
            token=token,
            params={"status": "pending", "limit": limit},
        )
        return d["items"]

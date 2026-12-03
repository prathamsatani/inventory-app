# WhatsApp bot

FastAPI service (Solution Design v0.2, section 7). It talks to the backend only over
its REST API and `/api/v1/internal` (backend/API.md), and keeps its own state in
Postgres schema `bot`.

M9 (this version): webhook with signature check and de-duplication, inbound worker
(per-phone order, rate limit), sign-up state machine, fixed replies by account state,
Approve/Deny buttons, and a minimal outbox dispatcher that sends inside the 24-hour
window. The LLM agent comes in M10.

```sh
cp .env.example .env        # fill in; never commit
uv sync
uv run alembic upgrade head
uv run uvicorn main:app --port 8100
```

| Path | |
|---|---|
| `GET /wa/webhook` | Meta's verification handshake |
| `POST /wa/webhook` | Messages and statuses; `X-Hub-Signature-256` required |
| `GET /healthz` | DB ping (internal only) |

## Checks

```sh
uv run ruff check . && uv run ruff format --check .
uv run python -m pytest -q      # real Postgres (database bot_test), fake WhatsApp and backend
```

Tests never call Meta or the backend: `tests/fakes.py` has `FakeWhatsApp` and
`FakeBackend`. `WA_GRAPH_BASE` can point the real client at a local fake Graph API
for end-to-end runs against a real backend.

## Commands

```
uv run python -m src.cli maintenance   # nightly: inbound > 7 days, idle sign-ups > 24 h
```

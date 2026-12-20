# WhatsApp bot

FastAPI service (Solution Design v0.2, section 7). It talks to the backend only over
its REST API and `/api/v1/internal` (backend/API.md), and keeps its own state in
a DynamoDB table (`src/store.py`). On AWS: webhook → SQS FIFO (per phone) →
`src/lambdas.process`; `src/lambdas.dispatch` delivers notifications.

Webhook with signature check and de-duplication, inbound worker (per-phone order,
rate limit), sign-up state machine, and fixed replies by account state. Active members
talk to the agent (`src/agent/`, Gemini free tier): tools filtered by the member's
permissions, every write held for a Confirm/Cancel tap, names replaced by `[[M<id>]]`
before the model sees them, quota paced through counters in the table, conversation
kept 30 days. The dispatcher sends the utility templates in `src/whatsapp/templates.py`
and falls back to free text inside the 24-hour window while one is not approved.

Several carts (SD v0.3 section 6): each Admin runs at most one cart for the shops they
own, and the backend routes every add or request to the cart of the shop's owner. The
tools read `GET /carts/open` once per message; `add_item` and `request_item` post
to `/items` (`request_item` with a shop sends `new_product` and needs a price; only
"not sure" posts to `/requests`) with `expect_cart_id`, so a confirmation that went stale
fails with `cart_changed`. Several changes in one message are confirmed together,
grouped by cart, with a "Not added" list for anything refused. Admin actions default
to the Admin's own cart (cart_id for Superadmins); `list_triage` and `route_request`
place "not sure" requests. Household-notification muting is hidden while FR-NOT-1 is
suspended.

```sh
cp .env.example .env        # fill in; never commit
uv sync
uv run python -c "from src.store import Store; Store().create_table()"   # DynamoDB Local
uv run uvicorn main:app --port 8100
```

| Path | |
|---|---|
| `GET /wa/webhook` | Meta's verification handshake |
| `POST /wa/webhook` | Messages and statuses; `X-Hub-Signature-256` required |
| `GET /healthz` | Table ping (internal only) |

## Checks

```sh
uv run ruff check . && uv run ruff format --check .
uv run python -m pytest -q      # moto, fake WhatsApp and backend
```

Tests never call Meta or the backend: `tests/fakes.py` has `FakeWhatsApp` and
`FakeBackend`. `WA_GRAPH_BASE` can point the real client at a local fake Graph API
for end-to-end runs against a real backend.

Templates: `uv run python -m src.whatsapp.templates submit|status` (Meta reviews them).

Forms (WhatsApp Flows: join, request_item, add_product) live in `flows/*.json`.
`uv run python -m src.forms publish|status` publishes them under those names, then set
`WA_FORMS=true` (SAM parameter `WaForms`). A published form can't be edited: deprecate
and rename the old one in WhatsApp Manager, then publish again. A form's answers run
the tool of the same name with no Confirm step: submitting is the confirmation.

Evals against the real model (uses free quota, not in CI; gate: 90 %, red team 100 %):

```sh
uv run python -m evals.run [name-filter]
```

Old inbound messages (7 days) and idle sign-ups (24 h) expire by DynamoDB TTL.

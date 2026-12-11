# Inventory API

FastAPI on DynamoDB (`src/db.py`); runs on AWS Lambda (`../template.yaml`, `../deploy/README.md`). Design: `docs/Solution_Design.docx`.

## Local development

```sh
docker compose up -d dynamodb    # from repo root: DynamoDB Local on :8001
export DYNAMODB_ENDPOINT=http://localhost:8001 AWS_ACCESS_KEY_ID=x AWS_SECRET_ACCESS_KEY=x AWS_DEFAULT_REGION=us-east-1
uv sync
uv run python -m src.cli init    # tables (local only) + roles and permissions
uv run python -m src.cli seed-demo   # optional demo data; every demo user's password is demo-password-1
uv run fastapi dev main.py       # http://localhost:8000/api/docs, /healthz
```

## Checks (same as CI)

```sh
uv run ruff check . && uv run ruff format --check .
uv run python -m pytest -q      # moto: no database needed
```

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `APP_ENV` | `development` | `production` requires `JWT_SECRET` and hides `/api/docs` |
| `APP_TABLE` / `AUDIT_TABLE` | `inventory-app` / `inventory-audit` | Set by template.yaml on AWS |
| `DYNAMODB_ENDPOINT` | unset | DynamoDB Local only |
| `ORIGIN_VERIFY` | unset | Set: every non-internal request needs this `X-Origin-Verify` header (CloudFront adds it) |
| `JWT_SECRET` | dev placeholder | Required in production, 32+ chars |
| `BOT_SERVICE_KEY` | unset | Same value as in `bot/.env`; 32+ chars. Unset: `/api/v1/internal/*` answers 503 |
| `CHANNEL_TOKEN_MINUTES` | `10` | Lifetime of the bot's per-user tokens |
| `CONSOLE_URL` | `FRONTEND_URL` | Base of one-time console-setup links |
| `FRONTEND_URL` | `http://localhost:3000` | Console origin: allowed `Origin` on writes and the base of reset links |
| `ACCESS_TOKEN_MINUTES` / `SESSION_MAX_DAYS` | `60` / `7` | Session cookie lifetime (renewed while in use) / absolute maximum |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM` | unset, `587` | Password-reset mail. Unset `SMTP_HOST`: the reset link is logged to stdout |

Settings come from the process environment only (`src/config.py`); there is no `.env` loading in the API.

## Commands

```
uv run python -m src.cli init               # roles and permissions (and tables, locally)
uv run python -m src.cli create-superadmin --email E --fname F --lname L [--phone +15551234567]   # asks for the password twice
uv run python -m src.cli set-password --email E   # reset a console password; signs out all sessions
uv run python -m src.cli maintenance   # daily (Lambda schedule on AWS): expire 14-day join requests; old notifications expire by TTL
uv run python -m src.cli seed-demo     # dev only
```

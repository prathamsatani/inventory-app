# Inventory API

FastAPI + SQLAlchemy 2.0 + Alembic on PostgreSQL. Design: `docs/Solution_Design.docx`.

## Local development

```sh
docker compose up -d db          # from repo root; or use Postgres.app with a `postgres` role
uv sync
uv run alembic upgrade head
uv run fastapi dev main.py       # http://localhost:8000/api/docs, /healthz
```

Default database: `postgresql+psycopg2://postgres@localhost:5432/inventory`.

## Checks (same as CI)

```sh
uv run ruff check . && uv run ruff format --check .
uv run alembic check
uv run python -m pytest -q
```

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `APP_ENV` | `development` | `production` requires the two below and hides `/api/docs` |
| `DATABASE_URL` | local dev DB | Required in production |
| `MIGRATION_DATABASE_URL` | `DATABASE_URL` | Used by Alembic |
| `JWT_SECRET` | dev placeholder | Required in production, 32+ chars |
| `BOT_SERVICE_KEY` | unset | Same value as in `bot/.env`; 32+ chars. Unset: `/api/v1/internal/*` answers 503 |
| `CHANNEL_TOKEN_MINUTES` | `10` | Lifetime of the bot's per-user tokens |
| `CONSOLE_URL` | `FRONTEND_URL` | Base of one-time console-setup links |

## Commands

```
uv run python -m src.cli create-superadmin --email E --fname F --lname L [--phone +15551234567]
uv run python -m src.cli maintenance   # nightly cron: expire 14-day join requests, drop 180-day notifications
uv run python -m src.cli seed-demo     # dev only
```

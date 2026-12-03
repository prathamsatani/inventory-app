# Deployment runbook (Solution Design v0.2, section 13)

## 1. Local development with a tunnel (M9 default)

Postgres is the local EDB install (or `docker compose up -d db`).

```sh
# Backend, with the same BOT_SERVICE_KEY as bot/.env (never echo it)
cd backend
export BOT_SERVICE_KEY="$(grep '^BOT_SERVICE_KEY=' ../bot/.env | cut -d= -f2-)"
uv run alembic upgrade head && uv run fastapi dev main.py          # :8000

# Bot
cd bot && uv sync && uv run alembic upgrade head
uv run uvicorn main:app --port 8100

# Public HTTPS address for Meta's webhook
cloudflared tunnel --url http://localhost:8100   # prints https://<random>.trycloudflare.com
```

In the Meta app: WhatsApp → Configuration → Webhook → callback URL
`https://<tunnel>/wa/webhook`, verify token = `WA_VERIFY_TOKEN` from bot/.env, then
subscribe to the **messages** field. A quick tunnel's URL changes on every start;
update the callback URL each time (a named Cloudflare tunnel keeps it fixed).

The first Superadmin needs a phone number to use the bot:
`uv run python -m src.cli create-superadmin --email … --fname … --lname … --phone +1…`
(or set it on an existing user with `PATCH /users/{id}`).

## 2. Production on one VM

Requirements: a small Linux VM (1 vCPU / 2 GB is plenty), Docker Engine with the
compose plugin, ports 80 and 443 open, and a DNS record for `DOMAIN` pointing at it.

```sh
git clone … /opt/inventory-app && cd /opt/inventory-app
cp deploy/.env.example deploy/.env     # fill in; chmod 600
cp bot/.env.example bot/.env           # fill in WhatsApp/Gemini; chmod 600
docker compose -f docker-compose.prod.yml --env-file deploy/.env up -d --build
docker compose -f docker-compose.prod.yml --env-file deploy/.env exec api \
  python -m src.cli create-superadmin --email … --fname … --lname … --phone +1…
crontab deploy/crontab.example          # adjust paths first
```

- Caddy gets the certificate by itself (ports 80/443 must be reachable).
- Routes: `/wa/*` → bot, `/api/v1/internal/*` → 404, `/api/*` → API, rest → console.
- Database roles (`deploy/postgres/init-roles.sh`, first start only): `api` owns the
  database and schema public, `bot_app` owns schema bot only.
- Both api and bot run their migrations when they start.
- Update: `git pull && docker compose … up -d --build`.
- Webhook URL in Meta: `https://<DOMAIN>/wa/webhook`.

## 3. Backups and restore

`deploy/backup.sh` (cron, 02:30) writes `pg_dump --format=custom` of the whole
database (public and bot) to `/var/backups/inventory`, keeping 14 days. Copy that
folder off the VM too.

Restore into a fresh stack:

```sh
docker compose -f docker-compose.prod.yml --env-file deploy/.env up -d db
docker compose … exec -T db pg_restore -U postgres -d inventory --clean --if-exists \
  < /var/backups/inventory/inventory-<stamp>.dump
docker compose … up -d
```

Test a restore once after the first deployment, and after any schema change.

## 4. Monitoring

- `GET /healthz` on api (:8000) and bot (:8100), inside the compose network
  (compose health checks use them).
- Alert if the oldest unprocessed inbound message is older than 2 minutes:
  `SELECT min(received_at) FROM bot.inbound_messages WHERE processed_at IS NULL`.
- Alert if notifications stay `pending` longer than 5 minutes:
  `SELECT min(created_at) FROM notifications WHERE channel_status = 'pending'`.

## 5. Meta setup checklist (design 13.4)

- [ ] Meta Business account verified; WhatsApp Business account; payment method.
- [ ] Developer app with the WhatsApp product. For development: the free test number
      and up to 5 registered recipient numbers.
- [ ] Production: a dedicated phone number with an approved display name that
      says it is the household's ordering assistant.
- [ ] System user with a permanent token (`whatsapp_business_messaging`,
      `whatsapp_business_management`) → `WA_ACCESS_TOKEN` (the API Setup token
      expires after 24 hours).
- [ ] App secret → `WA_APP_SECRET`; webhook URL + `WA_VERIFY_TOKEN`; subscribe to
      `messages`.
- [ ] The nine utility templates of design 7.10 submitted (approval can take days;
      submit early even though they are used from M11).
- [ ] Re-read the WhatsApp Business Messaging Policy on AI assistants before M10.
- [ ] Google AI Studio: project with no billing account; Gemini key; free-tier limits
      copied into `LLM_*`.

Until templates are approved (M11), the bot sends notifications only inside the
recipient's 24-hour window; outside it the outbox row is marked failed
(`outside_window_no_template`). An Admin who writes to the bot sees the waiting
join requests with Approve/Deny buttons.

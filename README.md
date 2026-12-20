# Shared Cart

A household ordering assistant: members add what they need from WhatsApp or the web console, each shop's items are collected in the cart of the Admin who looks after that shop, and the Admin places the order when the cart is ready.

<p align="center">
  <img src=".github/assets/phone-carts.png" alt="Open carts on a phone" width="260">
  &nbsp;
  <img src=".github/assets/phone-admin.png" alt="Admin home on a phone" width="260">
  &nbsp;
  <img src=".github/assets/phone-login.png" alt="Sign-in screen" width="260">
</p>

<p align="center">
  <img src=".github/assets/desktop-carts.png" alt="Open carts on a desktop" width="820">
</p>

## Features

- **WhatsApp bot.** Members talk to a Gemini-powered agent in plain language ("add two packs of AA batteries"). Every change it makes waits for a Confirm or Cancel tap. People sign up by messaging the number, and an Admin approves them from the chat or the console.
- **One cart per Admin.** Each vendor has an owner. Items are routed automatically to the open cart of the vendor's owner, with no approval step: an item not in the catalog only needs its shop and price, and it is added to the catalog. A "not sure" item becomes a request on a triage list. An Admin can change or remove anyone's line in their cart without the member being notified (it is audited).
- **Web console** (mobile first, light theme):
  - open carts, adding items, history and print-ready order summaries
  - catalog and CSV import, vendor ownership, member approval
  - analytics: spend trends, top products and market-basket pairs
  - user, role and permission management, and an audit log
- **Notifications.** In-app notifications, plus WhatsApp template messages for cart, item, request and join events. Outside the 24-hour window, a message is only sent if its template has been approved.
- **Role-based access.** Three roles: General User, Admin and Superadmin. Each role inherits the one before it, and permissions can be overridden per user. Every write is audited, along with which channel it came from.
- **Serverless on AWS.** Runs entirely on Lambda and DynamoDB behind CloudFront, deployed with a single SAM template and sized to stay inside the free tier.

## Architecture

```mermaid
flowchart LR
  subgraph Clients
    WA[WhatsApp]
    Web[Browser]
  end
  WA -- webhook --> Bot[Bot webhook<br/>Lambda]
  Bot --> Q[(SQS FIFO<br/>per phone)]
  Q --> Proc[Bot worker<br/>Lambda + Gemini]
  Web --> CF[CloudFront]
  CF -- "/*" --> Console[Console<br/>Next.js Lambda]
  CF -- "/api/*" --> API[API<br/>FastAPI Lambda]
  Proc -- REST + /internal --> API
  API --> DB[(DynamoDB<br/>app + audit)]
  Proc --> BotDB[(DynamoDB<br/>bot state)]
  DB -- stream --> Disp[Dispatcher<br/>Lambda]
  Disp -- templates --> WA
```

- The **API** owns all data and rules. The bot and the console are both just clients of it.
- The **console** calls `/api/*` from its own origin through CloudFront in production, or through the Next.js rewrite in development. The session is kept in an HttpOnly cookie.
- The **bot** handles each phone number's messages in order: they go through a FIFO queue grouped per phone. Its tools are filtered by the member's permissions.

## Repository layout

| Path | What | Stack |
|---|---|---|
| [`backend/`](backend/README.md) | REST API, RBAC, carts, analytics, audit, CLI | Python 3.12, FastAPI, DynamoDB |
| [`bot/`](bot/README.md) | WhatsApp webhook, onboarding, LLM agent, notification dispatcher | Python 3.12, FastAPI, Gemini, SQS |
| [`frontend/`](frontend/README.md) | Web console | Next.js 16, React 19, Tailwind 4, SWR, Recharts |
| [`deploy/`](deploy/README.md) | Build/deploy scripts and the operations runbook | AWS SAM |
| `template.yaml` | The whole AWS stack | CloudFormation / SAM |
| `docker-compose.yml` | DynamoDB Local for development | Docker |
| [`backend/API.md`](backend/API.md) | API contract shared by all three apps | |

## Quick start (local)

You need Docker, [uv](https://docs.astral.sh/uv/) and Node 22.

```sh
# 1. Database
docker compose up -d dynamodb                 # DynamoDB Local on :8001

# 2. API, in its own terminal
cd backend
export DYNAMODB_ENDPOINT=http://localhost:8001 AWS_ACCESS_KEY_ID=x AWS_SECRET_ACCESS_KEY=x AWS_DEFAULT_REGION=us-east-1
uv sync
uv run python -m src.cli init                 # tables, roles and permissions
uv run python -m src.cli seed-demo            # demo users, vendors and products (refused in production)
uv run fastapi dev main.py                    # http://localhost:8000/api/docs

# 3. Console, in another terminal
cd frontend
npm install
npm run dev                                   # http://localhost:3000
```

Sign in with one of the demo accounts. Every demo user has the password `demo-password-1`.

| Email | Role |
|---|---|
| `superadmin@example.org` | Superadmin |
| `admin@example.org` | Admin |
| `user1@example.org` … `user3@example.org` | General User (WhatsApp only, so the console refuses them) |

The bot is optional for local work. To run it against a real WhatsApp number, see [`bot/README.md`](bot/README.md) and section 1 of the [deployment runbook](deploy/README.md), which covers the secrets and a Cloudflare tunnel for Meta's webhook.

## Checks

CI runs the same checks on every push and pull request (`.github/workflows/ci.yml`):

```sh
cd backend  && uv run ruff check . && uv run ruff format --check . && uv run python -m pytest -q
cd bot      && uv run ruff check . && uv run ruff format --check . && uv run python -m pytest -q
cd frontend && npm run lint && npx next typegen && npx tsc --noEmit && npm run build
uvx cfn-lint template.yaml
```

The Python tests use moto and in-process fakes, so they need no database, WhatsApp or Gemini access. The bot also has LLM evals against the real model; they are not part of CI (`uv run python -m evals.run`).

## Deployment

```sh
deploy/build.sh && deploy/deploy.sh
```

The steps above deploy the stack named `inventory-app`. Parameters are read from the git-ignored file `deploy/.env.aws`.

The [runbook](deploy/README.md) covers the rest:
- the first deploy and why a second one is needed
- creating the first Superadmin
- the Meta webhook and templates
- backups, monitoring and the $1 budget alert

## Roles

| Role | Can |
|---|---|
| General User | Add to carts, make requests, see history, edit own profile. Mostly uses WhatsApp. |
| Admin | Also: run a cart for owned vendors, resolve requests, check out, manage the catalog, view analytics, approve members. |
| Superadmin | Also: manage users and roles, assign vendors, act on any cart, read the audit log. |

The full permission list is in [`backend/API.md`](backend/API.md#permissions-seeded).

## Security notes

- Secrets live only in `.env` files that git ignores (`bot/.env`, `deploy/.env.aws`) or in stack parameters. The only env file committed is [`bot/.env.example`](bot/.env.example).
- In production, CloudFront adds a secret `X-Origin-Verify` header, and the API rejects any request that doesn't carry it. CloudFront also blocks `/api/v1/internal/*`, which is reserved for the bot and needs `BOT_SERVICE_KEY`.
- Before the AI model sees a conversation, members' names are replaced with placeholders. Any write the agent makes needs an explicit confirmation.

## Design documents

The requirements (SRS) and solution design are Word documents in `docs/`. That folder is git-ignored and kept outside the repo. Requirement IDs such as `FR-OWN-10` and section references in code comments point into those documents.

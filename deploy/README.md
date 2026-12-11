# Deployment runbook (AWS Lambda + DynamoDB, `template.yaml`)

Layout: CloudFront (`https://<id>.cloudfront.net`, free TLS) serves the console
(Next.js on Lambda) and sends `/api/*` to the API Lambda with a secret
`X-Origin-Verify` header; `/api/v1/internal/*` is blocked at CloudFront. The bot
webhook has its own Function URL, which Meta calls directly. Inbound messages go
through an SQS FIFO queue (one group per phone); notifications are delivered by a
dispatcher Lambda triggered by the table stream and a 1-minute schedule.

## 1. Local development

```sh
docker compose up -d dynamodb                       # DynamoDB Local on :8001
export DYNAMODB_ENDPOINT=http://localhost:8001 AWS_ACCESS_KEY_ID=x AWS_SECRET_ACCESS_KEY=x AWS_DEFAULT_REGION=us-east-1

# Backend, with the same BOT_SERVICE_KEY as bot/.env (never echo it)
cd backend
export BOT_SERVICE_KEY="$(grep '^BOT_SERVICE_KEY=' ../bot/.env | cut -d= -f2-)"
uv run python -m src.cli init                       # tables + roles; seed-demo for demo data
uv run fastapi dev main.py                          # :8000

# Bot (leave ORIGIN_VERIFY empty locally unless the backend has it set)
cd bot && uv run python -c "from src.store import Store; Store().create_table()"
uv run uvicorn main:app --port 8100

# Public HTTPS address for Meta's webhook
cloudflared tunnel --url http://localhost:8100      # prints https://<random>.trycloudflare.com
```

Meta app: WhatsApp → Configuration → Webhook → callback `https://<tunnel>/wa/webhook`,
verify token = `WA_VERIFY_TOKEN`, subscribe to **messages**. A quick tunnel's URL
changes on every start.

## 2. Deploy to AWS

Needs the AWS CLI (logged in), the SAM CLI (`uv tool install aws-sam-cli`), uv and
Node 22. Everything stays inside the always-free tiers at household scale; the stack
adds a $1 budget alert.

Parameters live in `deploy/.env.aws` (git-ignored, chmod 600), one `Key=Value` per
line: `JwtSecret`, `BotServiceKey` (same as bot/.env), `OriginVerify` (generate the
three with `openssl rand -hex 32`), `WaPhoneNumberId`, `WaBusinessAccountId`,
`WaAppSecret`, `WaAccessToken`, `WaVerifyToken`, `GeminiApiKey`, `HouseholdTimezone`,
and optionally `AlertEmail` (budget and dead-letter alarms; confirm the SNS email).

```sh
deploy/build.sh      # .build/{api,bot,console}, Python deps as Linux arm64 wheels
deploy/deploy.sh     # sam deploy, stack inventory-app; secrets masked in the output
```

No `sam build`: the folders are complete, and it would reinstall the console's
trimmed node_modules.

Then:

1. **Second deploy:** add `PublicUrl=<ConsoleUrl output>` to `deploy/.env.aws` and
   run `deploy/deploy.sh` again (the API needs its public origin for CORS and links, and
   CloudFront's name is only known after the first deploy).
2. **Roles and the first Superadmin**, from your laptop with AWS credentials
   (`init` only seeds; it never creates tables on AWS):
   ```sh
   cd backend
   eval "$(aws configure export-credentials --format env)"   # `aws login` sessions need this for boto3
   export APP_TABLE=<AppTableName output> AUDIT_TABLE=<AuditTableName output> APP_ENV=production
   uv run python -m src.cli init
   uv run python -m src.cli create-superadmin --email … --fname … --lname … --phone +1…
   ```
   With `APP_ENV=production` also export `JWT_SECRET` (the `JwtSecret` value). The
   password is asked twice; run it in a real terminal. Forgotten password:
   `uv run python -m src.cli set-password --email …` (signs out all sessions).
3. **Meta webhook:** callback URL = the `WebhookUrl` output, verify token =
   `WaVerifyToken`, subscribe to **messages**.
4. Check: the console loads at `ConsoleUrl`; `ConsoleUrl/api/v1/internal/identify`
   returns 404; `ApiFunctionUrl` without the origin header returns 403.

Updates: `deploy/build.sh && deploy/deploy.sh`.

The Lambda Web Adapter layer version is the `WebAdapterLayerVersion` parameter
(30 = 1.1.0 in us-east-2 on 2026-12-09).

New accounts have a Lambda concurrency limit of 10, so the template reserves none
(AWS refuses reservations that leave fewer than 10 unreserved). Raise it for free
in Service Quotas if it ever binds.

## 3. Backups

Tables use `DeletionPolicy: Retain`, so deleting the stack keeps the data.
Point-in-time recovery is **off**: it is billed per GB stored (cents a month at this
size, not $0). To turn it on, add
`PointInTimeRecoverySpecification: {PointInTimeRecoveryEnabled: true}` to `AppTable`
and `AuditTable`. Free alternative: an on-demand backup from the DynamoDB console
before risky changes (also billed per GB while kept).

## 4. Monitoring

- CloudWatch alarm on the inbound dead-letter queue (messages that failed 5 times)
  → `AlertEmail`.
- Budget alert at $1 → `AlertEmail`.
- Logs: CloudWatch Logs, one group per function (`sam logs -n ApiFunction --tail`).
- Billing → Free Tier usage: check after the first week of real use.

## 5. Meta setup checklist (design 13.4)

- [ ] Meta business portfolio (free; an individual can create one) with a WhatsApp
      Business account and a payment method. **Business Verification is not needed**
      (decision of 2026-12-03): unverified portfolios get the live API with about 250
      business-initiated recipients per 24 h and up to 2 numbers, enough for the
      household. Trade-off: no verified badge, and the display name may stay
      unapproved.
- [ ] Developer app with the WhatsApp product. For development: the free test number
      and up to 5 registered recipient numbers.
- [ ] Production: a dedicated phone number with a display name (approval may need
      verification) that says it is the household's ordering assistant.
- [ ] System user with a permanent token (`whatsapp_business_messaging`,
      `whatsapp_business_management`) → `WA_ACCESS_TOKEN` (the API Setup token
      expires after 24 hours).
- [ ] App secret → `WA_APP_SECRET`; webhook URL + `WA_VERIFY_TOKEN`; subscribe to
      `messages`.
- [ ] Subscribe the app to the WhatsApp Business account, or no webhooks arrive
      even with the callback saved: `POST /{WA_BUSINESS_ACCOUNT_ID}/subscribed_apps`
      with `WA_ACCESS_TOKEN` (check with `GET` on the same path; the app's name
      must be listed).
- [ ] The nine utility templates of design 7.10 submitted (approval can take days;
      submit early even though they are used from M11).
- [ ] Re-read the WhatsApp Business Messaging Policy on AI assistants before M10.
- [ ] Google AI Studio: project with no billing account; Gemini key; free-tier limits
      copied into `LLM_*`.

The bot sends the approved template first (it works with the window closed). If Meta
refuses it, for example because it is still pending, the bot falls back to free text,
which only works inside the recipient's 24-hour window; outside it the outbox row is
marked failed (`outside_window_no_template`). Check approvals with
`cd bot && uv run python -m src.whatsapp.templates status`. An Admin who writes to the bot sees the waiting
join requests with Approve/Deny buttons.

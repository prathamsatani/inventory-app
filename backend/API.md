# API contract (v1)

The source of truth for parallel backend/frontend/bot work. Requirement IDs refer to
`docs/SRS_v0.3.docx`; design sections to `docs/Solution_Design_v0.3.docx` (v1.0 numbers
in older notes refer to `docs/SRS.docx` / `docs/Solution_Design.docx`). The running API also
serves OpenAPI at `/api/openapi.json`. If you change a shape, update this file.

## Conventions

- Base path `/api/v1`. JSON only, snake_case. The browser calls it same-origin through
  the Next.js rewrite `/api/:path*` → `${API_ORIGIN}/api/:path*` (default `http://localhost:8000`).
- Auth: HttpOnly cookie `session` (JWT), set by login / console setup, renewed by the API
  on any response when < 30 min remain. `Authorization: Bearer <jwt>` is also accepted.
  The WhatsApp bot uses Bearer **bot tokens** (claim `ch: "wa"`, 10 min, never renewed,
  refused as a cookie) issued by `POST /internal/identify`; audit rows record
  `channel: "bot"` for actions taken with them, `"console"` otherwise.
- Timestamps: ISO 8601 UTC. Dates: `YYYY-MM-DD`, in the household's time zone (`HOUSEHOLD_TIMEZONE`, default UTC) for `from`/`to` filters and monthly buckets. **Money: decimal strings** (`"12.50"`).
  Analytics ratios (support/confidence/lift): JSON numbers.
- Lists: `?limit=` (default 50, max 200) & `?offset=` → `{ "items": [...], "total": n }`.
- `UserRef` = `{ "id": 1, "name": "Jane Doe" }`.
- Errors (every non-2xx): `{ "error": { "code": "...", "message": "...", "fields": {field: msg} | null } }`.
  401 → frontend redirects to `/login?next=`. 403 missing permission. 404 not found (also
  for resources whose existence must not leak). 409 state conflict. 422 validation. 429 rate limit.
  Named 409 codes: `cart_closed`, `open_cart_exists`, `requests_pending`,
  `cart_empty`, `last_superadmin`, `email_taken`, `phone_taken`, `cannot_modify_self`,
  `not_pending`, `not_denied`, `not_deactivated`, `not_sending`, `conflict`; v0.3: `cart_not_open`,
  `cart_changed`, `vendor_owned`, `vendor_in_open_cart`, `owner_has_open_cart`, `already_handled`.
  Named 403: `no_console_access`, `not_cart_owner`. Named 422 (v0.3): `vendor_unowned`,
  `vendor_inactive`, `no_vendors`, `wrong_owner`, `invalid_owner`, `product_inactive`.
  Some errors carry extra keys next to `code`/`message` (e.g. `not_pending` on a join
  decision adds `status` and `decided_by: UserRef|null`).
- Polled endpoints (`GET /carts/open`, `GET /notifications/unread-count`) send `ETag`
  and honour `If-None-Match` with `304`.

## Permissions (seeded)

| Role | Adds (inherits parent's) |
|---|---|
| General User | user:edit_own, catalog:read, cart:read, cart:edit_own, request:create, history:read |
| Admin | catalog:manage, cart:manage_any, request:resolve, cart:create, cart:checkout, order:export, analytics:view, user:approve |
| Superadmin | user:manage, cart:delete, rbac:manage, audit:read, cart:manage_all, vendor:assign |

**Ownership rule (v0.3, FR-OWN-12).** Each vendor has at most one owner (`owner_id`), a user
holding cart:create. Each owner has at most one open cart, and that cart only holds their
vendors' items. cart:manage_any, request:resolve and cart:checkout act only on carts the user
owns, unless they hold cart:manage_all; otherwise 403 `not_cart_owner`. Viewing any cart is
not restricted.

## Auth & users — owner: auth agent

Members join on WhatsApp (see Internal); there is no web registration. The console is
for users with an **Admin-level permission** (any permission General User lacks).
```
POST /auth/login      {email, password} → 200 Me (+cookie) | 401 invalid_credentials | 429 rate_limited (5 failed attempts per email or IP in the current and previous 15-min window)
                      | 403 no_console_access (right password, General-User-only; no cookie)
                      Needs status "active" and a password (bot-only members have none).
POST /auth/logout     → 204 (revokes all of the user's sessions, clears cookie)
POST /auth/password-reset/request {email} → 202 always; at most 5 emails per address per 15 min, then none are sent. Dev (no SMTP_HOST): link logged to stdout.
POST /auth/password-reset/confirm {token, password} → 204
POST /auth/console-setup/link  Admin-level, any session (the bot calls it with a bot token)
                      → {url, expires_in_minutes: 30} | 403 no_console_access
                      url = `${CONSOLE_URL}/console-setup?token=…`, one-time.
POST /auth/console-setup/confirm {token, email, password} → 200 Me (+cookie)
                      | 400 invalid_token (expired/used/other kind) | 409 email_taken | 422
                      Sets console email + password; ends the user's other sessions/bot tokens.
GET  /users/me        → Me
PATCH /users/me       {fname?, lname?, contact_number?, region?, cart_label?} → Me
      cart_label (≤ 40): what members see as the name of this owner's carts; default "<fname>'s cart".
POST /users/me/password {current_password, new_password} → 204 (+fresh cookie; other sessions revoked)
GET   /users/me/preferences          → {mute_broadcasts}
PATCH /users/me/preferences {mute_broadcasts} → {mute_broadcasts}
      Mutes cart.created / cart.checked_out on WhatsApp only (FR-NOT-8). Those are not sent
      in v0.3 (FR-NOT-1 suspended); the field is kept for when they return.
```
`Me` = `{id, email|null, phone_number|null, fname, lname, contact_number, region, cart_label, status,
is_active, created_at, role: {id, name}, permissions: [string]}`. `status` is
`pending|active|denied|deactivated`; `is_active` = (status == "active"). `phone_number` is E.164.
(`permissions` = effective permissions; the UI uses it to hide controls.)

```
GET   /users?q=&role_id=&status=&is_active=&limit&offset  user:manage → Page<UserAdmin>
      q matches name, email or phone.
GET   /users/{id}                                     user:manage → UserDetail
PATCH /users/{id} {fname?, lname?, contact_number?, region?, email?, phone_number?}
      user:manage → UserDetail | 409 email_taken | phone_taken. phone_number accepts
      "+44 7700 900123" / "447700900123", stored "+447700900123"; audited as user.phone_changed.
POST  /users/{id}/deactivate | /reactivate            user:manage → UserDetail
      reactivate of a pending/denied account → 409 not_deactivated (use approve/deny).
GET   /users/join-requests?status=pending|denied&limit&offset  user:approve
      → Page<{id, fname, lname, phone_number, status, requested_at}> (oldest first)
POST  /users/{id}/approve | /deny                     user:approve → UserDetail
      | 409 not_pending {status, decided_by} — first decision wins (FR-ONB-7).
      Notifies the requester (member.approved / member.denied).
POST  /users/{id}/clear-denial                        user:approve → 204 | 409 not_denied
      Deletes the denied account so the number may ask again (audited with the row).
PUT   /users/{id}/role {role_id}                      rbac:manage → UserDetail
      Role changes, deactivation and overrides that take cart:create away: 409
      owner_has_open_cart while the user has an open cart; otherwise their vendors become
      unowned (vendor.unowned to vendor:assign holders, FR-ADM-11).
PUT   /users/{id}/overrides/{permission} {allow: bool} rbac:manage → UserDetail
DELETE /users/{id}/overrides/{permission}             rbac:manage → UserDetail
GET   /roles        rbac:manage → [{id, name, parent_id, permissions: [string], effective_permissions: [string]}]
POST  /roles {name, parent_id, permissions: [string]} rbac:manage → Role
PATCH /roles/{id} {name?, parent_id?, permissions?}   rbac:manage → Role
GET   /permissions  rbac:manage → [{id, name}]
GET   /audit?actor_id=&action=&entity_type=&from=&to=&limit&offset  audit:read
      → Page<{id, actor: UserRef|null, action, entity_type, entity_id, before, after, ip, created_at}>
```
`UserAdmin` = Me minus `permissions`. `UserDetail` = Me + `overrides: [{permission, allow}]`.
Users cannot change their own role/overrides/active state (403 cannot_modify_self). Changing the email or phone_number of a user who holds rbac:manage also needs rbac:manage (403). Changes
leaving no active user with rbac:manage → 409 last_superadmin.

## Catalog — owner: carts agent

```
GET   /vendors?include_inactive=false                 catalog:read → Page<Vendor>
      Unowned vendors are listed only for catalog:manage holders (FR-OWN-7).
POST  /vendors {name, contact_email?, phone?, website?, notes?, owner_id?}  catalog:manage or request:resolve → 201 Vendor
      Owner (FR-OWN-5): owner_id only with vendor:assign (403 otherwise; default unowned);
      anyone else who holds cart:create owns what they create. Unowned → vendor.unowned.
PATCH /vendors/{id} {…, is_active?, owner_id?}        catalog:manage → Vendor
      owner_id needs vendor:assign; 422 invalid_owner (not a cart:create holder);
      409 vendor_in_open_cart (the old owner's open cart has a line or request for it).
POST  /vendors/{id}/claim                             cart:create → Vendor | 409 vendor_owned (owned or inactive)
POST  /vendors/{id}/release                           cart:create, own vendor (403) → Vendor | 409 vendor_in_open_cart
GET   /products?q=&vendor_id=&include_inactive=false&limit&offset  catalog:read → Page<Product>
      Products of unowned vendors only for catalog:manage holders.
GET   /products/{id}                                  catalog:read → Product (inactive too) | 404
POST  /products {vendor_id, name, price, weight?, url?, sku?}  catalog:manage or request:resolve → 201 Product | 422 vendor_inactive
PATCH /products/{id} {…, is_active?}                  catalog:manage → Product | 422 vendor_inactive (moving to an inactive vendor)
POST  /products/import  multipart `file` CSV (header: name,vendor,price,weight,url,sku; unknown vendors created)
      catalog:manage → {created, updated, errors: [{row, message}]}  (rows for inactive vendors are errors)
      New vendors get the FR-OWN-5 owner as for POST /vendors.
```
`url`, `website` and `req_url` must be `http://` or `https://` URLs (422 otherwise). Free-text
`notes`, `note`, `req_description`, `req_notes` are capped at 2000 chars.
`Vendor` = `{id, name, contact_email, phone, website, notes, is_active, owner: UserRef|null}`
`Product` = `{id, name, price, weight, url, sku, is_active, vendor: {id, name}, cart: ProductCart|null}`
(weight: string|null). `ProductCart` = `{owner: UserRef, title, open_cart_id: int|null}`: the cart
the product goes to (title = the open cart's title, else the owner's label); null when unowned.

## Carts, requests, checkout, history — owner: carts agent

```
GET  /carts/open                        cart:read → [CartView] (the caller's own first)   (ETag)
POST /carts {title?, target_date?}      cart:create → 201 CartView | 409 open_cart_exists (own open cart)
     | 422 no_vendors. The caller becomes the owner; title defaults to their cart label.
GET  /carts?status=ordered&from=&to=&vendor_id=&product_id=&owner_id=&limit&offset   history:read (status defaults to ordered)
     → Page<{id, title, owner: UserRef, status, created_at, ordered_at, ordered_by: UserRef|null, item_count, total_cost}>
GET  /carts/{id}                        history:read → CartView (ordered carts use snapshot prices/names);
     open carts also need cart:read (403), cancelled carts need cart:manage_any (404 otherwise)
POST /carts/{id}/cancel                 cart:delete → CartView (open carts only)
POST /items {product_id, quantity, expect_cart_id?}   cart:edit_own → 201 {cart: CartRef, item: Item}
     Routed (FR-OWN-10): to the open cart of the product's vendor owner; adds to own existing
     line. 404 | 422 product_inactive | 422 vendor_unowned (Superadmins alerted ≤ once a day) |
     409 cart_not_open {owner: UserRef, title} | 409 cart_changed {cart_id, title} (≠ expect_cart_id).
PATCH /carts/{id}/items/{item_id} {quantity}       owner, or cart:manage_any in a cart one runs → Item
DELETE /carts/{id}/items/{item_id}                 same → 204
POST /requests {req_name, quantity, vendor_id: int|null, expect_cart_id?, req_description?, req_brand?,
     req_url?, req_estimated_price?, req_notes?}   request:create → 201 {cart: CartRef|null, request: Request}
     vendor_id is required: a vendor routes like POST /items (same errors, + 422 vendor_inactive);
     null ("not sure") puts it on the triage list (cart null).
PATCH /carts/{id}/requests/{item_id} {…same fields, no vendor}  owner, pending only → Request
DELETE /carts/{id}/requests/{item_id}                owner, pending only → 204
POST /carts/{id}/requests/{item_id}/resolve  {product_id} | {new_product: {name, price, weight?, url?, sku?,
     vendor_id? | new_vendor: {name, contact_email?, phone?, website?}}}   request:resolve, cart one runs → Item
     | 422 wrong_owner (the product's vendor is not the cart owner's). A new vendor is owned by the cart owner.
POST /carts/{id}/requests/{item_id}/reject {reason}  request:resolve, cart one runs → 204
POST /carts/{id}/requests/{item_id}/route {vendor_id: int|null}  request:resolve, cart one runs
     → {cart: CartRef|null, request: Request}: to the open cart of that vendor's owner (same id),
     or back to the triage list (null). Errors as POST /requests. Audited request.moved.
GET  /requests/triage                   request:create → [Request] open triage requests
     (request:resolve holders: all; others: their own)
PATCH /requests/triage/{id} {…}         requester, open only → Request
DELETE /requests/triage/{id}            requester, open only → 204 (withdrawn)
POST /requests/triage/{id}/route {vendor_id}   request:resolve → {cart: CartRef, request: Request}
POST /requests/triage/{id}/reject {reason}     request:resolve → 204 (requester notified)
     Triage actions on a request already handled: 409 already_handled {handled_by: UserRef|null,
     action: taken|rejected|withdrawn} — the first action wins (FR-REQ-9).
POST /carts/{id}/checkout               cart:checkout, cart one runs → Summary | 409 requests_pending | cart_empty | cart_closed
     (idempotent: re-checkout of an ordered cart returns its Summary)
GET  /carts/{id}/summary                order:export → Summary
GET  /carts/{id}/summary.csv?vendor_id= order:export → text/csv (attachment)
GET  /carts/{id}/vendor-notes           history:read → [VendorNote]
POST /carts/{id}/vendor-notes {vendor_id, vendor_order_ref?, note?}  cart:checkout, cart one runs, ordered carts only → 201 VendorNote
GET  /me/history?limit&offset           history:read
     → Page<{cart: {id, title, ordered_at}, product_name, vendor_name, quantity, unit_price, subtotal}>
```
```jsonc
// CartView
{ "id": 42, "title": "October order", "target_date": "2026-10-20", "status": "open|ordered|cancelled",
  "owner": UserRef, "created_by": UserRef, "created_at": "…", "ordered_by": UserRef|null, "ordered_at": "…"|null,
  "vendors": [ { "vendor": {"id": 7, "name": "Acme"}, "subtotal": "184.50",
                 "items": [Item] } ],
  "pending_requests": [Request],          // excluded from all totals (FR-REQ-5)
  "totals": { "items": 61, "estimated_cost": "412.80" } }
// Item
{ "id": 901, "product": {"id": 55, "name": "A4 paper", "price": "6.15"}, "quantity": 30,
  "subtotal": "184.50", "owner": UserRef, "can_edit": true, "added_at": "…",
  "request": null | {req_name, req_description, req_brand, req_url, req_vendor_id, req_estimated_price, req_notes} }
// Request (pending item request)
{ "id": 950, "quantity": 4, "owner": UserRef, "can_edit": true, "added_at": "…", "detail_score": 3,
  "req_name": "…", "req_description": …, "req_brand": …, "req_url": …, "req_vendor_id": int|null,
  "req_estimated_price": "…"|null, "req_notes": … }
// Summary (per-vendor order, quantities summed across users)
{ "cart_id": 42, "status": "ordered", "ordered_at": "…"|null,
  "vendors": [ { "vendor": {"id": 7, "name": "Acme"}, "subtotal": "…",
                 "lines": [ {"product_id": 55, "product_name": "…", "quantity": 30, "unit_price": "6.15", "subtotal": "184.50"} ] } ],
  "grand_total": "…" }
// CartRef
{ "id": 42, "title": "Groceries", "owner": UserRef }
// VendorNote
{ "id": 1, "vendor_id": 7, "vendor_order_ref": "PO-123", "note": "…", "created_by": UserRef, "created_at": "…" }
```
`can_edit` is computed server-side (owner, or cart:manage_any in a cart the viewer runs, and
cart open); the UI never re-derives it. `detail_score` = number of optional request fields
filled (UI warns at 0; the vendor does not count).

Events the carts agent emits (via `src.notifications.service.notify` and `src.audit.service.log`):
cart.created (audit only; no notification in v0.3), cart.checkout (audit only), cart.cancelled
(audit), item.changed_by_admin / item.removed_by_admin (owner + audit), request.submitted (the
receiving cart's owner; triage: users with request:resolve; a moved request: the receiving owner
with data.moved_by), request.resolved / request.rejected (requester + audit), request.moved and
request.triage_rejected (audit), vendor.unowned (vendor:assign holders), vendor.claimed /
vendor.released / vendor.owner_changed and catalog.* (audit).

Each notification also carries `data` (template parameters for WhatsApp, design 7.10):

| type | data |
|---|---|
| cart.created | {cart, by} |
| cart.checked_out | {cart, by, total} |
| item.changed_by_admin / item.removed_by_admin | {by, product, change, cart} |
| request.submitted | {by, request, quantity, item_id, cart, moved_by?} (cart = title or "the triage list") |
| request.resolved | {request, product, price, cart} |
| request.rejected | {request, reason, cart} |
| member.join_requested (to user:approve holders) | {name, phone, user_id} |
| member.approved / member.denied (to the requester) | {fname} |
| vendor.unowned (v0.3) | {vendor, why} |

## Notifications — owner: notifications/analytics agent

```
GET  /notifications?unread=false&limit&offset   authenticated (own) → Page<Notification>
GET  /notifications/unread-count                authenticated → {count}   (ETag)
POST /notifications/{id}/read                   own only (404 otherwise) → 204
POST /notifications/read-all                    → 204
```
`Notification` = `{id, type, message, entity_type, entity_id, created_at, read_at, channel_status, data}`
`channel_status` = WhatsApp delivery: `pending|sending|sent|delivered|read|failed|skipped`
`data` = the facts behind the message (cart, product, by, …), per type; may be null.
(skipped: muted broadcast, no phone, recipient not active, or older than 24 h when claimed).

## Analytics — owner: notifications/analytics agent

All `analytics:view`; computed from **ordered carts only** with snapshot prices. All accept
`from`/`to` (dates, optional), `owner_id` (cart owner, optional) and `format=csv` (returns text/csv of `items`).
```
GET /analytics/trends?bucket=month|cart  → {items: [{bucket, label, spend, quantity, distinct_products, distinct_contributors}]}
GET /analytics/top-products?by=quantity|spend&limit=10 → {items: [{product_id, product_name, quantity, spend}]}
GET /analytics/vendors                   → {items: [{vendor_id, vendor_name, spend, quantity}]}
GET /analytics/basket?min_support=0.1&min_confidence=0.3&unit=cart|user
     → {baskets: N, items: [{a: {id, name}, b: {id, name}, support, confidence, lift}]}
GET /analytics/participation             → {items: [{user: UserRef, carts, items}]}
GET /analytics/suggestions               → {items: [{product_id, product_name, vendor_name, carts_ordered_in}]}
GET /analytics/owners                    → {items: [{owner: UserRef, spend, quantity, carts}]}
```
`bucket` is `"2026-10"` (month) or the cart id as a string; `label` is a display label.
Spend values are money strings.

## Internal (bot only) — owner: bot

Header `X-Service-Key: <BOT_SERVICE_KEY>` on every call (401 `invalid_service_key`; 503
`bot_disabled` when the API has no key). Not in OpenAPI; Caddy answers 404 for
`/api/v1/internal/*` from outside. Phones may be sent as WhatsApp ids (`15551234567`).
```
POST /internal/identify {phone}
     → {state: unknown|pending|active|denied|deactivated,
        user: {id, fname, role, permissions}|null, token: string|null}   (user/token: active only)
POST /internal/join {phone, fname, lname} → 201 {user_id} | 409 phone_taken
     Creates a pending General User, audits member.join_requested (actor null),
     notifies user:approve holders.
POST /internal/outbox/claim {limit=20 (1–100)}
     → [{id, type, message, data, entity: {type, id}, recipient: {user_id, phone, fname, status}}]
     Rows pending (or sending with an expired lease), FOR UPDATE SKIP LOCKED, oldest first;
     each becomes "sending" with a 2-minute lease and attempts+1. Rows that should not go out
     are set "skipped" (not returned); a lease that expires on the 3rd attempt → "failed".
POST /internal/outbox/{id}/result {status: sent|failed, wa_message_id?, error?} → 204
     | 404 | 409 not_sending. failed with attempts < 3 → back to pending.
POST /internal/outbox/status {wa_message_id, status: delivered|read|failed} → 204
     Delivery receipts; never move a row backwards; unknown ids ignored.
```


# Shared Cart frontend

Next.js 16 (App Router), React 19, TypeScript, Tailwind 4, SWR. Read `AGENTS.md` first: this Next.js version differs from older docs (see `node_modules/next/dist/docs/`).

## Run

```
npm install
npm run dev          # http://localhost:3000
npx tsc --noEmit && npm run lint && npm run build
```

Env: `API_ORIGIN` (default `http://localhost:8000`) - the backend; `/api/*` is rewritten to it (`next.config.ts`), so the browser is same-origin and the HttpOnly `session` cookie just works. No frontend test runner is installed.

## Layout

```
src/proxy.ts              optimistic redirect to /login?next= when no session cookie
src/app/(auth)/           login, forgot-password, reset-password, console-setup (centred card)
src/app/(app)/            authenticated shell: layout fetches /users/me (real auth check), AppHeader, error/loading
  page.tsx                open carts (one section each; adds are routed by the server)
  history/ ...  notifications/  profile/ (cart label)
  admin/cart              my cart | triage tabs, other open carts (read-only unless cart:manage_all)
  admin/vendors           my vendors: claim/release, cart label
  admin/, superadmin/     catalog (vendor owners), members, analytics (owner filter), users, roles, audit
src/lib/api/types.ts      hand-written from backend/API.md
src/lib/api/client.ts     browser client (see below)
src/lib/api/server.ts     server-only: serverGet(path), getMe() (cached per request)
src/lib/session.tsx       SessionProvider / useSession
src/lib/format.ts         formatMoney / formatDate / formatDateTime
src/lib/useSubmit.ts      form submit state (busy, error, fields)
src/lib/nav.ts            Admin/Superadmin pages + permissions: drives the sidebar sub-links and the hub tiles
src/components/ui/        primitives (import from "@/components/ui")
src/components/AppHeader.tsx   shell: desktop sidebar (lg+), phone top bar + bottom tab bar, notifications bell
src/components/cart|history|admin|superadmin   feature screens (VendorGroup is reusable)
```

## Data conventions

- Server Components fetch initial data with `serverGet<T>(path)` -> `{status, data}` (cookie forwarded) and pass it to a Client Component as `fallbackData`.
- Client Components use `useApi<T>(key, swrConfig?)` (key is relative to `/api/v1`, null skips) and mutate with `api.post/patch/put/del` then `mutate()`. 401 anywhere redirects to `/login?next=` (except `/auth/*`).
- Errors are `ApiError {status, code, message, fields}`. Money stays a string; display with `formatMoney`, never do float math. `can_edit` comes from the API.
- `const { me, can } = useSession(); can("order:export")` hides controls; the API still enforces.

## Primitives (`@/components/ui`)

Button(variant primary|secondary|danger|ghost) - Input/Select/Textarea({label,error,hint}) + `FormError`, `fieldErrors(e)` - Dialog({open,onClose,title,wide}) - ConfirmDialog({open,title,message,confirmLabel,onConfirm,onClose}) - EmptyState/ErrorState({error,onRetry})/Spinner/Skeleton - Tabs({id,tabs,value,onChange}) (segmented control) - ToastProvider/`useToast()(text, isError?)` - Table({caption, flat?, stack?})/Th/Td (`flat`: no card, for tables already inside one; `stack`: rows become cards below 640px) - Icon({name}) (inline SVG set in `ui/Icon.tsx`).

Form pattern: `const {busy,error,fields,run} = useSubmit(); onSubmit: run(() => api.post(...))`, then `<Input error={fields.name} />` and `<FormError message={error}/>`.

## Conventions

Mobile-first (360px); tables collapse to cards below 640px; semantic HTML, labelled inputs, `aria-live` for updates; every data view has loading/error/empty states; use `.no-print` to hide things when printing.

## Theme

Light only: warm ivory background, white cards, terracotta accent; serif headings (Source Serif 4) over Geist. All colours are CSS variables in `src/app/globals.css`, exposed to Tailwind via `@theme inline` (`bg-surface`, `bg-surface-2`, `text-muted`, `bg-primary`, `bg-primary-soft`, `text-primary-ink`, `shadow-card`, `shadow-pop`, ...). Use the tokens, not hex values; `h1` is serif by default, `font-serif` for other headings. Contrast: primary on white 5.0:1, muted on ivory 5.2:1; keep new pairs at 4.5:1 or more. Dialogs are bottom sheets on phones and centred cards from 640px.

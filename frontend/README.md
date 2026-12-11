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
src/app/(auth)/           login, register, forgot-password, reset-password (centred card)
src/app/(app)/            authenticated shell: layout fetches /users/me (real auth check), header, error/loading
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
src/components/ui/        primitives (import from "@/components/ui")
src/components/cart|history|notifications|AppHeader   feature components (VendorGroup is reusable)
```

## Data conventions

- Server Components fetch initial data with `serverGet<T>(path)` -> `{status, data}` (cookie forwarded) and pass it to a Client Component as `fallbackData`.
- Client Components use `useApi<T>(key, swrConfig?)` (key is relative to `/api/v1`, null skips) and mutate with `api.post/patch/put/del` then `mutate()`. 401 anywhere redirects to `/login?next=` (except `/auth/*`).
- Errors are `ApiError {status, code, message, fields}`. Money stays a string; display with `formatMoney`, never do float math. `can_edit` comes from the API.
- `const { me, can } = useSession(); can("order:export")` hides controls; the API still enforces.

## Primitives (`@/components/ui`)

Button(variant primary|secondary|danger|ghost) - Input/Select/Textarea({label,error,hint}) + `FormError`, `fieldErrors(e)` - Dialog({open,onClose,title,wide}) - ConfirmDialog({open,title,message,confirmLabel,onConfirm,onClose}) - EmptyState/ErrorState({error,onRetry})/Spinner/Skeleton - Tabs({id,tabs,value,onChange}) - ToastProvider/`useToast()(text, isError?)` - Table/Th/Td.

Form pattern: `const {busy,error,fields,run} = useSubmit(); onSubmit: run(() => api.post(...))`, then `<Input error={fields.name} />` and `<FormError message={error}/>`.

## Conventions

Mobile-first (360px); tables collapse to cards below 640px; semantic HTML, labelled inputs, `aria-live` for updates; every data view has loading/error/empty states; light/dark via CSS tokens in `globals.css`; use `.no-print` to hide things when printing.

"use client";
import Link from "next/link";
import { useState } from "react";
import type { KeyedMutator } from "swr";
import { ApiError, api, useApi, useOpenCarts } from "@/lib/api/client";
import type { CartItem, CartView, ItemRequest, Page, Vendor } from "@/lib/api/types";
import { formatDate, formatMoney } from "@/lib/format";
import { useSession } from "@/lib/session";
import { useSubmit } from "@/lib/useSubmit";
import { Button, ConfirmDialog, Dialog, EmptyState, ErrorState, FormError, Input, Select, Spinner, Tabs, useToast } from "@/components/ui";
import { VendorGroup } from "@/components/cart/VendorGroup";
import { CheckoutDialog } from "./CheckoutDialog";
import { RejectDialog, ResolveRequestDialog } from "./ResolveRequestDialog";

function CreateCart({ ownsVendors, onCreated }: { ownsVendors: boolean; onCreated: () => Promise<unknown> }) {
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const [title, setTitle] = useState("");
  const [target, setTarget] = useState("");
  return (
    <div className="space-y-4">
      <EmptyState title="Your cart isn’t open">
        {ownsVendors ? (
          "Open it so members can add items from your shops."
        ) : (
          <>
            You don’t look after any shops yet.{" "}
            <Link href="/admin/vendors" className="underline">
              Claim some
            </Link>{" "}
            to open a cart.
          </>
        )}
      </EmptyState>
      <form
        className="max-w-md space-y-3"
        onSubmit={async (e) => {
          e.preventDefault();
          const ok = await run(async () => {
            try {
              await api.post("/carts", { title: title.trim() || undefined, target_date: target || undefined });
            } catch (err) {
              if (err instanceof ApiError && err.code === "open_cart_exists") {
                toast("Your cart is already open. Refreshing…", true);
                await onCreated();
                return;
              }
              throw err;
            }
          });
          if (ok) await onCreated();
        }}
      >
        <Input label="Title (optional)" hint="Defaults to your cart label." value={title} onChange={(e) => setTitle(e.target.value)} error={fields.title} maxLength={200} />
        <Input label="Target date (optional)" type="date" value={target} onChange={(e) => setTarget(e.target.value)} error={fields.target_date} />
        <FormError message={error} />
        <Button type="submit" disabled={busy || !ownsVendors}>
          {busy ? "Opening…" : "Open my cart"}
        </Button>
      </form>
    </div>
  );
}

/** Cart management: my cart, the triage list, and the other Admins' open carts (SD 7). */
export function AdminCart() {
  const { me, can } = useSession();
  const { data: carts, error, isLoading, mutate } = useOpenCarts();
  const vendors = useApi<Page<Vendor>>("/vendors?limit=200");
  const [tab, setTab] = useState<"mine" | "triage">("mine");

  if (isLoading && carts === undefined) return <Spinner />;
  if (error && !carts) return <ErrorState error={error} onRetry={() => mutate()} />;
  const own = carts?.find((c) => c.owner.id === me.id);
  const others = carts?.filter((c) => c.owner.id !== me.id) ?? [];
  const allVendors = vendors.data?.items ?? [];
  const openOwners = new Set((carts ?? []).map((c) => c.owner.id));
  const ownsVendors = allVendors.some((v) => v.owner?.id === me.id && v.is_active);

  return (
    <div className="space-y-6">
      <h1 className="text-2xl md:text-3xl">Cart management</h1>
      {can("request:resolve") && (
        <Tabs
          id="cartmgmt"
          value={tab}
          onChange={setTab}
          tabs={[
            { value: "mine", label: "My cart" },
            { value: "triage", label: "Triage" },
          ]}
        />
      )}
      <div id="cartmgmt-panel" role="tabpanel" aria-labelledby={`cartmgmt-tab-${tab}`}>
        {tab === "triage" ? (
          <Triage vendors={allVendors} openOwners={openOwners} onMoved={() => mutate()} />
        ) : own ? (
          <RunCart cart={own} vendors={allVendors} openOwners={openOwners} mutate={mutate} />
        ) : can("cart:create") ? (
          <CreateCart ownsVendors={ownsVendors} onCreated={() => mutate()} />
        ) : (
          <EmptyState title="You don’t run a cart" />
        )}
      </div>
      {tab === "mine" && others.length > 0 && (
        <section aria-labelledby="others-h" className="space-y-4">
          <h2 id="others-h" className="font-serif text-xl font-medium">
            Other open carts
          </h2>
          {others.map((c) =>
            can("cart:manage_all") ? (
              <div key={c.id} className="rounded-xl border border-border bg-surface shadow-card p-4">
                <RunCart cart={c} vendors={allVendors} openOwners={openOwners} mutate={mutate} />
              </div>
            ) : (
              <ReadOnlyCart key={c.id} cart={c} />
            ),
          )}
        </section>
      )}
    </div>
  );
}

function ReadOnlyCart({ cart }: { cart: CartView }) {
  return (
    <details className="rounded-xl border border-border bg-surface shadow-card p-4">
      <summary className="cursor-pointer">
        <span className="font-semibold">{cart.title ?? "Open cart"}</span>{" "}
        <span className="text-sm text-muted">
          · {cart.owner.name} · {cart.totals.items} items · {formatMoney(cart.totals.estimated_cost)} · {cart.pending_requests.length} pending
        </span>
      </summary>
      <div className="mt-3 space-y-4">
        {cart.vendors.length === 0 ? <p className="text-sm text-muted">Empty.</p> : cart.vendors.map((g) => <VendorGroup key={g.vendor.id} group={g} />)}
      </div>
    </details>
  );
}

/** Move a request to a vendor's cart, or (from a cart) back to the triage list (FR-REQ-10). */
function MoveDialog({
  request,
  fromCart,
  vendors,
  openOwners,
  onClose,
  onDone,
}: {
  request: ItemRequest | null;
  fromCart: CartView | null;
  vendors: Vendor[];
  openOwners: Set<number>; // owners with an open cart: the only possible destinations
  onClose: () => void;
  onDone: () => void;
}) {
  const toast = useToast();
  const { busy, error, run } = useSubmit();
  const [to, setTo] = useState("");
  const targets = vendors.filter((v) => v.is_active && v.owner && v.owner.id !== fromCart?.owner.id);
  const TRIAGE = "triage";
  const firstOpen = targets.find((v) => openOwners.has(v.owner!.id));
  const pick = to || (fromCart ? TRIAGE : String(firstOpen?.id ?? ""));
  return (
    <Dialog open={!!request} onClose={onClose} title="Move request">
      {request && (
        <form
          className="space-y-3"
          onSubmit={async (e) => {
            e.preventDefault();
            const vendor_id = pick === TRIAGE ? null : Number(pick);
            const base = fromCart ? `/carts/${fromCart.id}/requests/${request.id}` : `/requests/triage/${request.id}`;
            const ok = await run(async () => {
              try {
                await api.post(`${base}/route`, { vendor_id });
              } catch (err) {
                if (err instanceof ApiError && (err.code === "already_handled" || err.status === 404)) {
                  toast(err.message, true);
                  return;
                }
                throw err;
              }
              toast(vendor_id === null ? "Moved to the triage list" : "Request moved");
            });
            if (ok) {
              setTo("");
              onDone();
              onClose();
            }
          }}
        >
          <p className="text-sm">
            Move <strong>{request.req_name}</strong> × {request.quantity} ({request.owner.name}) to:
          </p>
          <Select label="Destination" value={pick} onChange={(e) => setTo(e.target.value)}>
            {fromCart && <option value={TRIAGE}>The triage list</option>}
            {targets.map((v) => (
              <option key={v.id} value={v.id} disabled={!openOwners.has(v.owner!.id)}>
                {v.name} ({v.owner!.name}’s cart{openOwners.has(v.owner!.id) ? "" : ", not open"})
              </option>
            ))}
          </Select>
          <FormError message={error} />
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy || !pick}>
              {busy ? "Moving…" : "Move"}
            </Button>
          </div>
        </form>
      )}
    </Dialog>
  );
}

function RequestDetails({ r, vendors }: { r: ItemRequest; vendors: Vendor[] }) {
  const shop = vendors.find((v) => v.id === r.req_vendor_id);
  return (
    <div>
      <p className="font-medium">
        {r.req_name} × {r.quantity}
      </p>
      <p className="text-muted">
        {r.owner.name}
        {r.req_brand && ` · ${r.req_brand}`}
        {shop && ` · shop: ${shop.name}`}
        {r.req_estimated_price && ` · est. ${formatMoney(r.req_estimated_price)}`}
      </p>
      {r.req_description && <p className="text-muted">{r.req_description}</p>}
      {r.req_notes && <p className="text-muted">Notes: {r.req_notes}</p>}
      {r.req_url && !/^https?:\/\//i.test(r.req_url) && <p className="text-muted break-all">Link: {r.req_url}</p>}
      {r.req_url && /^https?:\/\//i.test(r.req_url) && (
        <a href={r.req_url} target="_blank" rel="noopener noreferrer" className="underline">
          Link
        </a>
      )}
      {r.detail_score === 0 && <p className="text-warning-fg">No details were provided with this request.</p>}
    </div>
  );
}

/** Requests whose member wasn't sure of the shop: any Admin places or rejects them (FR-REQ-9). */
function Triage({ vendors, openOwners, onMoved }: { vendors: Vendor[]; openOwners: Set<number>; onMoved: () => void }) {
  const { data, error, isLoading, mutate } = useApi<ItemRequest[]>("/requests/triage", { refreshInterval: 5000 });
  const [moving, setMoving] = useState<ItemRequest | null>(null);
  const [rejecting, setRejecting] = useState<ItemRequest | null>(null);
  if (isLoading && !data) return <Spinner />;
  if (error && !data) return <ErrorState error={error} onRetry={() => mutate()} />;
  const done = () => {
    mutate();
    onMoved();
  };
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted">Requests whose member wasn’t sure which shop. Move each to the right cart, or reject it.</p>
      {!data?.length ? (
        <EmptyState title="The triage list is empty" />
      ) : (
        <ul className="divide-y divide-border rounded-xl border border-border bg-surface shadow-card">
          {data.map((r) => (
            <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
              <RequestDetails r={r} vendors={vendors} />
              <div className="flex gap-1">
                <Button variant="secondary" className="min-h-8 px-3 py-1" onClick={() => setMoving(r)}>
                  Move to…
                </Button>
                <Button variant="ghost" className="min-h-8 px-3 py-1 text-danger" onClick={() => setRejecting(r)}>
                  Reject
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}
      <MoveDialog request={moving} fromCart={null} vendors={vendors} openOwners={openOwners} onClose={() => setMoving(null)} onDone={done} />
      <RejectDialog cartId={null} request={rejecting} onClose={() => setRejecting(null)} onDone={done} />
    </div>
  );
}

/** One cart the viewer runs: their own, or any for cart:manage_all holders. */
function RunCart({
  cart,
  vendors,
  openOwners,
  mutate,
}: {
  cart: CartView;
  vendors: Vendor[];
  openOwners: Set<number>;
  mutate: KeyedMutator<CartView[]>;
}) {
  const { me, can } = useSession();
  const toast = useToast();
  const [removing, setRemoving] = useState<CartItem | null>(null);
  const [resolving, setResolving] = useState<ItemRequest | null>(null);
  const [rejecting, setRejecting] = useState<ItemRequest | null>(null);
  const [moving, setMoving] = useState<ItemRequest | null>(null);
  const [checkout, setCheckout] = useState(false);
  const [cancelling, setCancelling] = useState(false);

  const pending = cart.pending_requests;
  const actions = (i: CartItem) =>
    i.can_edit && (
      <Button variant="ghost" className="min-h-8 px-2 py-1 text-danger" onClick={() => setRemoving(i)} aria-label={`Remove ${i.product.name}`}>
        Remove
      </Button>
    );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="font-serif text-xl font-medium">{cart.title ?? "Open cart"}</h2>
          <p className="text-sm text-muted">
            Run by {cart.owner.id === me.id ? "you" : cart.owner.name}
            {cart.target_date && ` · target ${formatDate(cart.target_date)}`}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link href="/" className="inline-flex min-h-10 items-center rounded-md border border-border bg-surface px-4 py-2 text-sm font-medium">
            Open cart page
          </Link>
          {can("cart:delete") && (
            <Button variant="danger" onClick={() => setCancelling(true)}>
              Cancel cart
            </Button>
          )}
          {can("cart:checkout") && <Button onClick={() => setCheckout(true)}>Check out…</Button>}
        </div>
      </div>

      <div aria-live="polite" className="rounded-xl bg-surface-2 p-3 text-sm">
        <p className="flex flex-wrap gap-x-6 gap-y-1">
          <span>
            <strong>{cart.totals.items}</strong> items
          </span>
          <span>
            Estimated cost <strong>{formatMoney(cart.totals.estimated_cost)}</strong>
          </span>
          <span>
            <strong>{pending.length}</strong> pending requests
          </span>
        </p>
        <p className="mt-1 text-xs text-muted">Totals exclude pending requests.</p>
      </div>

      {cart.vendors.length === 0 ? (
        <EmptyState title="This cart is empty" />
      ) : (
        <div className="space-y-4">
          {cart.vendors.map((g) => (
            <VendorGroup key={g.vendor.id} group={g} renderActions={actions} />
          ))}
        </div>
      )}

      <section aria-labelledby={`pending-${cart.id}-h`} className="space-y-2">
        <h3 id={`pending-${cart.id}-h`} className="text-lg font-semibold">
          Pending requests
        </h3>
        {pending.length === 0 ? (
          <p className="text-sm text-muted">No pending requests.</p>
        ) : (
          <ul className="divide-y divide-border rounded-xl border border-border bg-surface shadow-card">
            {pending.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
                <RequestDetails r={r} vendors={vendors} />
                {can("request:resolve") && (
                  <div className="flex gap-1">
                    <Button variant="secondary" className="min-h-8 px-3 py-1" onClick={() => setResolving(r)}>
                      Resolve
                    </Button>
                    <Button variant="secondary" className="min-h-8 px-3 py-1" onClick={() => setMoving(r)}>
                      Move to…
                    </Button>
                    <Button variant="ghost" className="min-h-8 px-3 py-1 text-danger" onClick={() => setRejecting(r)}>
                      Reject
                    </Button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      <MoveDialog request={moving} fromCart={cart} vendors={vendors} openOwners={openOwners} onClose={() => setMoving(null)} onDone={() => mutate()} />
      <ResolveRequestDialog cartId={cart.id} ownerId={cart.owner.id} request={resolving} onClose={() => setResolving(null)} onDone={() => mutate()} />
      <RejectDialog cartId={cart.id} request={rejecting} onClose={() => setRejecting(null)} onDone={() => mutate()} />
      <CheckoutDialog cartId={cart.id} pendingCount={pending.length} open={checkout} onClose={() => setCheckout(false)} onStale={() => mutate()} />
      <ConfirmDialog
        open={!!removing}
        title="Remove item"
        message={`Remove ${removing?.product.name ?? "this item"} (${removing?.owner.name ?? ""}) from the cart?`}
        confirmLabel="Remove"
        onClose={() => setRemoving(null)}
        onConfirm={async () => {
          if (!removing) return; // no `!`: the React Compiler would read .id during render
          await api.del(`/carts/${cart.id}/items/${removing.id}`);
          await mutate();
        }}
      />
      <ConfirmDialog
        open={cancelling}
        title="Cancel cart"
        message={`Cancel ${cart.title ?? "this cart"}? Its items will not be ordered and this cannot be undone.`}
        confirmLabel="Cancel cart"
        onClose={() => setCancelling(false)}
        onConfirm={async () => {
          await api.post(`/carts/${cart.id}/cancel`);
          toast("Cart cancelled");
          await mutate(undefined, { revalidate: true });
        }}
      />
    </div>
  );
}

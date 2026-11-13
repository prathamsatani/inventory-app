"use client";
import Link from "next/link";
import { useState } from "react";
import { ApiError, api, useCurrentCart } from "@/lib/api/client";
import type { CartItem, ItemRequest } from "@/lib/api/types";
import { formatDate, formatMoney } from "@/lib/format";
import { useSession } from "@/lib/session";
import { useSubmit } from "@/lib/useSubmit";
import { Button, ConfirmDialog, EmptyState, ErrorState, FormError, Input, Spinner, useToast } from "@/components/ui";
import { VendorGroup } from "@/components/cart/VendorGroup";
import { CheckoutDialog } from "./CheckoutDialog";
import { RejectDialog, ResolveRequestDialog } from "./ResolveRequestDialog";

function CreateCart({ onCreated }: { onCreated: () => Promise<unknown> }) {
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const [title, setTitle] = useState("");
  const [target, setTarget] = useState("");
  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-bold">Cart management</h1>
      <EmptyState title="There is no open cart">Start one so everyone can add items.</EmptyState>
      <form
        className="max-w-md space-y-3"
        onSubmit={async (e) => {
          e.preventDefault();
          const ok = await run(async () => {
            try {
              await api.post("/carts", { title: title.trim() || undefined, target_date: target || undefined });
            } catch (err) {
              if (err instanceof ApiError && err.code === "open_cart_exists") {
                toast("A cart is already open. Refreshing…", true);
                await onCreated();
                return;
              }
              throw err;
            }
          });
          if (ok) await onCreated();
        }}
      >
        <Input label="Title (optional)" value={title} onChange={(e) => setTitle(e.target.value)} error={fields.title} maxLength={200} />
        <Input label="Target date (optional)" type="date" value={target} onChange={(e) => setTarget(e.target.value)} error={fields.target_date} />
        <FormError message={error} />
        <Button type="submit" disabled={busy}>
          {busy ? "Creating…" : "Create cart"}
        </Button>
      </form>
    </div>
  );
}

export function AdminCart() {
  const { can } = useSession();
  const toast = useToast();
  const { data: cart, error, isLoading, mutate } = useCurrentCart();
  const [removing, setRemoving] = useState<CartItem | null>(null);
  const [resolving, setResolving] = useState<ItemRequest | null>(null);
  const [rejecting, setRejecting] = useState<ItemRequest | null>(null);
  const [checkout, setCheckout] = useState(false);
  const [cancelling, setCancelling] = useState(false);

  if (isLoading && cart === undefined) return <Spinner />;
  if (error && !cart) return <ErrorState error={error} onRetry={() => mutate()} />;
  if (!cart) return can("cart:create") ? <CreateCart onCreated={() => mutate()} /> : <EmptyState title="There is no open cart" />;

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
          <h1 className="text-2xl font-bold">{cart.title ?? "Open cart"}</h1>
          <p className="text-sm text-muted">
            Started by {cart.created_by.name}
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

      <div aria-live="polite" className="rounded-lg border border-border bg-surface p-3 text-sm">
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

      <section aria-labelledby="pending-h" className="space-y-2">
        <h2 id="pending-h" className="text-lg font-semibold">
          Pending requests
        </h2>
        {pending.length === 0 ? (
          <p className="text-sm text-muted">No pending requests.</p>
        ) : (
          <ul className="divide-y divide-border rounded-lg border border-border">
            {pending.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
                <div>
                  <p className="font-medium">
                    {r.req_name} × {r.quantity}
                  </p>
                  <p className="text-muted">
                    {r.owner.name}
                    {r.req_brand && ` · ${r.req_brand}`}
                    {r.req_preferred_vendor && ` · vendor: ${r.req_preferred_vendor}`}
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
                {can("request:resolve") && (
                  <div className="flex gap-1">
                    <Button variant="secondary" className="min-h-8 px-3 py-1" onClick={() => setResolving(r)}>
                      Resolve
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

      <ResolveRequestDialog cartId={cart.id} request={resolving} onClose={() => setResolving(null)} onDone={() => mutate()} />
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
        message="Cancel this cart? Its items will not be ordered and this cannot be undone."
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

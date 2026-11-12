"use client";
import Link from "next/link";
import { useState } from "react";
import { ApiError, api, useApi } from "@/lib/api/client";
import type { CartItem, CartView, ItemRequest } from "@/lib/api/types";
import { formatDate, formatMoney } from "@/lib/format";
import { useSession } from "@/lib/session";
import { Button, ConfirmDialog, Dialog, EmptyState, ErrorState, Spinner, useToast } from "@/components/ui";
import { AddItemDialog } from "./AddItemDialog";
import { RequestForm } from "./RequestForm";
import { VendorGroup } from "./VendorGroup";

/** Open cart. `initial` is the server-rendered CartView (null if none/unavailable); polls every 5 s. */
export function CartScreen({ initial }: { initial: CartView | null }) {
  const { me, can } = useSession();
  const toast = useToast();
  const { data: cart, error, isLoading, mutate } = useApi<CartView>("/carts/current", {
    fallbackData: initial ?? undefined,
    refreshInterval: 5000,
    shouldRetryOnError: false,
  });
  const [mineOnly, setMineOnly] = useState(false);
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<CartItem | null>(null);
  const [editing, setEditing] = useState<ItemRequest | null>(null);
  const [withdrawing, setWithdrawing] = useState<ItemRequest | null>(null);

  /** Shared failure path: a 409 cart_closed means someone checked out; refresh instead of erroring. */
  function fail(e: unknown) {
    if (e instanceof ApiError && e.code === "cart_closed") toast("This cart was just checked out. Refreshing…", true);
    else toast(e instanceof Error ? e.message : "Something went wrong", true);
    return mutate();
  }

  if (error && !(error instanceof ApiError && error.status === 404 && error.code === "no_open_cart") && !cart)
    return <ErrorState error={error} onRetry={() => mutate()} />;
  if (isLoading && !cart) return <Spinner />;
  if (!cart || (error instanceof ApiError && error.status === 404))
    return (
      <EmptyState title="There is no open cart right now">
        {can("cart:create") ? (
          <Link href="/admin/cart" className="underline">
            Start a new cart
          </Link>
        ) : (
          "You will be notified when a new cart opens."
        )}
        <div className="mt-3">
          <Link href="/history" className="underline">
            Browse past orders
          </Link>
        </div>
      </EmptyState>
    );

  const mine = (o: { owner: { id: number } }) => !mineOnly || o.owner.id === me.id;
  const groups = cart.vendors.map((g) => ({ ...g, items: g.items.filter(mine) })).filter((g) => g.items.length);
  const pending = cart.pending_requests.filter(mine);

  async function setQty(item: CartItem, quantity: number) {
    if (quantity < 1) return;
    try {
      await mutate(api.patch(`/carts/${cart!.id}/items/${item.id}`, { quantity }).then(() => undefined), {
        optimisticData: {
          ...cart!,
          vendors: cart!.vendors.map((g) => ({
            ...g,
            items: g.items.map((i) => (i.id === item.id ? { ...i, quantity } : i)),
          })),
        },
        rollbackOnError: true,
        populateCache: false,
        revalidate: true,
      });
    } catch (e) {
      await fail(e);
    }
  }

  const stepper = (i: CartItem) =>
    i.can_edit ? (
      <span className="inline-flex items-center gap-1">
        <Button variant="secondary" className="min-h-8 px-2 py-0" aria-label={`Decrease quantity of ${i.product.name}`} disabled={i.quantity <= 1} onClick={() => setQty(i, i.quantity - 1)}>
          −
        </Button>
        <span aria-live="polite" className="min-w-6 text-center">
          {i.quantity}
        </span>
        <Button variant="secondary" className="min-h-8 px-2 py-0" aria-label={`Increase quantity of ${i.product.name}`} onClick={() => setQty(i, i.quantity + 1)}>
          +
        </Button>
      </span>
    ) : (
      i.quantity
    );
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
        {can("cart:edit_own") && <Button onClick={() => setAdding(true)}>Add item</Button>}
      </div>

      <div aria-live="polite" className="rounded-lg border border-border bg-surface p-3 text-sm">
        <p className="flex flex-wrap gap-x-6 gap-y-1">
          <span>
            <strong>{cart.totals.items}</strong> items
          </span>
          <span>
            Estimated cost <strong>{formatMoney(cart.totals.estimated_cost)}</strong>
          </span>
        </p>
        {cart.vendors.length > 0 && (
          <ul className="mt-1 flex flex-wrap gap-x-4 text-muted">
            {cart.vendors.map((g) => (
              <li key={g.vendor.id}>
                {g.vendor.name}: {formatMoney(g.subtotal)}
              </li>
            ))}
          </ul>
        )}
        <p className="mt-1 text-xs text-muted">Totals exclude pending requests.</p>
      </div>

      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={mineOnly} onChange={(e) => setMineOnly(e.target.checked)} />
        My items only
      </label>

      {groups.length === 0 ? (
        <EmptyState title={mineOnly ? "You have no items in this cart" : "This cart is empty"}>
          {can("cart:edit_own") && "Use “Add item” to get started."}
        </EmptyState>
      ) : (
        <div className="space-y-4">
          {groups.map((g) => (
            <VendorGroup key={g.vendor.id} group={g} renderQty={stepper} renderActions={actions} />
          ))}
        </div>
      )}

      <section aria-labelledby="pending-h" className="space-y-2">
        <h2 id="pending-h" className="text-lg font-semibold">
          Pending review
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
                    {r.req_estimated_price && ` · est. ${formatMoney(r.req_estimated_price)}`}
                  </p>
                </div>
                {r.can_edit && (
                  <div className="flex gap-1">
                    <Button variant="secondary" className="min-h-8 px-3 py-1" onClick={() => setEditing(r)}>
                      Edit
                    </Button>
                    <Button variant="ghost" className="min-h-8 px-3 py-1 text-danger" onClick={() => setWithdrawing(r)}>
                      Withdraw
                    </Button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      <AddItemDialog
        open={adding}
        cartId={cart.id}
        onClose={() => setAdding(false)}
        onChanged={async () => {
          await mutate();
        }}
      />
      <ConfirmDialog
        open={!!removing}
        title="Remove item"
        message={`Remove ${removing?.product.name ?? "this item"} from the cart?`}
        confirmLabel="Remove"
        onClose={() => setRemoving(null)}
        onConfirm={async () => {
          try {
            await api.del(`/carts/${cart.id}/items/${removing!.id}`);
            await mutate();
          } catch (e) {
            await fail(e);
          }
        }}
      />
      <ConfirmDialog
        open={!!withdrawing}
        title="Withdraw request"
        message={`Withdraw your request for ${withdrawing?.req_name ?? "this item"}?`}
        confirmLabel="Withdraw"
        onClose={() => setWithdrawing(null)}
        onConfirm={async () => {
          try {
            await api.del(`/carts/${cart.id}/requests/${withdrawing!.id}`);
            await mutate();
          } catch (e) {
            await fail(e);
          }
        }}
      />
      <Dialog open={!!editing} onClose={() => setEditing(null)} title="Edit request" wide>
        {editing && (
          <RequestForm
            initial={editing}
            submitLabel="Save"
            onCancel={() => setEditing(null)}
            onSubmit={async (body) => {
              try {
                await api.patch(`/carts/${cart.id}/requests/${editing.id}`, body);
              } catch (e) {
                if (e instanceof ApiError && (e.code === "cart_closed" || e.code === "not_pending")) {
                  setEditing(null);
                  await fail(e);
                  return;
                }
                throw e;
              }
              setEditing(null);
              await mutate();
            }}
          />
        )}
      </Dialog>
    </div>
  );
}

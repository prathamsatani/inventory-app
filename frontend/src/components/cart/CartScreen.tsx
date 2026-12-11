"use client";
import Link from "next/link";
import { useState } from "react";
import type { KeyedMutator } from "swr";
import { ApiError, api, useOpenCarts } from "@/lib/api/client";
import type { CartItem, CartView, ItemRequest } from "@/lib/api/types";
import { formatDate, formatMoney } from "@/lib/format";
import { useSession } from "@/lib/session";
import { Button, ConfirmDialog, Dialog, EmptyState, ErrorState, Spinner, useToast } from "@/components/ui";
import { AddItemDialog } from "./AddItemDialog";
import { RequestForm } from "./RequestForm";
import { VendorGroup } from "./VendorGroup";

/** The open carts, one section each. `initial` is the server-rendered list (null if unavailable); polls every 5 s. */
export function CartScreen({ initial }: { initial: CartView[] | null }) {
  const { can } = useSession();
  const { data: carts, error, isLoading, mutate } = useOpenCarts(initial ? { fallbackData: initial } : undefined);
  const [mineOnly, setMineOnly] = useState(false);
  const [adding, setAdding] = useState(false);

  if (error && !carts) return <ErrorState error={error} onRetry={() => mutate()} />;
  if (isLoading && carts === undefined) return <Spinner />;
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h1 className="text-2xl md:text-3xl">Open carts</h1>
        {can("cart:edit_own") && !!carts?.length && <Button onClick={() => setAdding(true)}>Add item</Button>}
      </div>
      {!carts?.length ? (
        <EmptyState title="There is no open cart right now">
          {can("cart:create") ? (
            <Link href="/admin/cart" className="underline">
              Open your cart
            </Link>
          ) : (
            "Carts are opened by the Admins who run them."
          )}
          <div className="mt-3">
            <Link href="/history" className="underline">
              Browse past orders
            </Link>
          </div>
        </EmptyState>
      ) : (
        <>
          <p className="text-sm text-muted">Each item goes to the cart of the Admin who looks after its shop.</p>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={mineOnly} onChange={(e) => setMineOnly(e.target.checked)} />
            My items only
          </label>
          {carts.map((c) => (
            <CartSection key={c.id} cart={c} carts={carts} mutate={mutate} mineOnly={mineOnly} />
          ))}
        </>
      )}
      <AddItemDialog
        open={adding}
        onClose={() => setAdding(false)}
        onChanged={async () => {
          await mutate();
        }}
      />
    </div>
  );
}

function CartSection({
  cart,
  carts,
  mutate,
  mineOnly,
}: {
  cart: CartView;
  carts: CartView[];
  mutate: KeyedMutator<CartView[]>;
  mineOnly: boolean;
}) {
  const { me, can } = useSession();
  const toast = useToast();
  const [removing, setRemoving] = useState<CartItem | null>(null);
  const [editing, setEditing] = useState<ItemRequest | null>(null);
  const [withdrawing, setWithdrawing] = useState<ItemRequest | null>(null);

  /** Shared failure path: a 409 cart_closed means someone checked out; refresh instead of erroring. */
  function fail(e: unknown) {
    if (e instanceof ApiError && e.code === "cart_closed") toast("This cart was just checked out. Refreshing…", true);
    else toast(e instanceof Error ? e.message : "Something went wrong", true);
    return mutate();
  }

  const mine = (o: { owner: { id: number } }) => !mineOnly || o.owner.id === me.id;
  const groups = cart.vendors.map((g) => ({ ...g, items: g.items.filter(mine) })).filter((g) => g.items.length);
  const pending = cart.pending_requests.filter(mine);

  async function setQty(item: CartItem, quantity: number) {
    if (quantity < 1) return;
    try {
      const changed = {
        ...cart,
        vendors: cart.vendors.map((g) => ({
          ...g,
          items: g.items.map((i) => (i.id === item.id ? { ...i, quantity } : i)),
        })),
      };
      await mutate(api.patch(`/carts/${cart.id}/items/${item.id}`, { quantity }).then(() => undefined), {
        optimisticData: carts.map((c) => (c.id === cart.id ? changed : c)),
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
    <section aria-labelledby={`cart-${cart.id}-h`} className="space-y-4 rounded-xl border border-border bg-surface shadow-card p-4">
      <div>
        <h2 id={`cart-${cart.id}-h`} className="font-serif text-xl font-medium">
          {cart.title ?? "Open cart"}
        </h2>
        <p className="text-sm text-muted">
          Run by {cart.owner.id === me.id ? "you" : cart.owner.name}
          {cart.target_date && ` · target ${formatDate(cart.target_date)}`}
        </p>
      </div>

      <div aria-live="polite" className="rounded-xl bg-surface-2 p-3 text-sm">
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

      <div className="space-y-2">
        <h3 className="text-lg font-semibold">
          Pending review
        </h3>
        {pending.length === 0 ? (
          <p className="text-sm text-muted">No pending requests.</p>
        ) : (
          <ul className="divide-y divide-border rounded-xl border border-border bg-surface shadow-card">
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
      </div>

      <ConfirmDialog
        open={!!removing}
        title="Remove item"
        message={`Remove ${removing?.product.name ?? "this item"} from the cart?`}
        confirmLabel="Remove"
        onClose={() => setRemoving(null)}
        onConfirm={async () => {
          if (!removing) return;
          try {
            await api.del(`/carts/${cart.id}/items/${removing.id}`);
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
          if (!withdrawing) return;
          try {
            await api.del(`/carts/${cart.id}/requests/${withdrawing.id}`);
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
    </section>
  );
}

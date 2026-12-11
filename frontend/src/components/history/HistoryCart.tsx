"use client";
import Link from "next/link";
import { useState } from "react";
import { useApi } from "@/lib/api/client";
import type { CartView, VendorNote } from "@/lib/api/types";
import { formatDateTime, formatMoney } from "@/lib/format";
import { useSession } from "@/lib/session";
import { EmptyState, ErrorState, Spinner, Tabs } from "@/components/ui";
import { VendorGroup } from "@/components/cart/VendorGroup";

export function HistoryCart({ cartId }: { cartId: string }) {
  const { can } = useSession();
  const { data: cart, error, isLoading, mutate } = useApi<CartView>(`/carts/${cartId}`);
  const notes = useApi<VendorNote[]>(`/carts/${cartId}/vendor-notes`);
  const [sel, setSel] = useState<string | null>(null);
  if (isLoading) return <Spinner />;
  if (error) return <ErrorState error={error} onRetry={() => mutate()} />;
  if (!cart) return null;
  const tabs = cart.vendors.map((g) => ({ value: String(g.vendor.id), label: g.vendor.name }));
  const active = cart.vendors.find((g) => String(g.vendor.id) === sel) ?? cart.vendors[0];
  const vendorNotes = notes.data?.filter((n) => n.vendor_id === active?.vendor.id) ?? [];
  return (
    <div className="space-y-4">
      <Link href="/history" className="text-sm underline">
        ← History
      </Link>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h1 className="text-2xl md:text-3xl">{cart.title ?? `Cart #${cart.id}`}</h1>
          <p className="text-sm text-muted">
            {cart.status === "ordered"
              ? `Ordered ${formatDateTime(cart.ordered_at)}${cart.ordered_by ? ` by ${cart.ordered_by.name}` : ""}`
              : `Status: ${cart.status}`}
          </p>
          <p className="text-sm">
            {cart.totals.items} items · <strong>{formatMoney(cart.totals.estimated_cost)}</strong>
          </p>
        </div>
        {can("order:export") && (
          <Link href={`/history/${cart.id}/print`} className="rounded-md border border-border bg-surface px-4 py-2 text-sm font-medium">
            Print summary
          </Link>
        )}
        {can("cart:checkout") && cart.status === "ordered" && (
          <Link href={`/admin/cart/${cart.id}`} className="rounded-md border border-border bg-surface px-4 py-2 text-sm font-medium">
            Vendor notes
          </Link>
        )}
      </div>
      {!active ? (
        <EmptyState title="This cart has no items" />
      ) : (
        <>
          <Tabs id="vendor" tabs={tabs} value={String(active.vendor.id)} onChange={setSel} />
          <div id="vendor-panel" role="tabpanel" aria-labelledby={`vendor-tab-${active.vendor.id}`} className="space-y-3">
            <VendorGroup group={active} />
            <section aria-label="Vendor notes">
              <h2 className="mb-1 font-semibold">Vendor notes</h2>
              {notes.isLoading ? (
                <Spinner />
              ) : notes.error ? (
                <ErrorState error={notes.error} onRetry={() => notes.mutate()} />
              ) : vendorNotes.length === 0 ? (
                <p className="text-sm text-muted">No notes for this vendor.</p>
              ) : (
                <ul className="space-y-2 text-sm">
                  {vendorNotes.map((n) => (
                    <li key={n.id} className="rounded-md border border-border p-2">
                      {n.vendor_order_ref && <p className="font-medium">Order ref: {n.vendor_order_ref}</p>}
                      {n.note && <p>{n.note}</p>}
                      <p className="text-xs text-muted">
                        {n.created_by.name} · {formatDateTime(n.created_at)}
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        </>
      )}
    </div>
  );
}

"use client";
import { useRouter } from "next/navigation";
import { ApiError, api, useApi } from "@/lib/api/client";
import type { Summary } from "@/lib/api/types";
import { formatMoney } from "@/lib/format";
import { useSubmit } from "@/lib/useSubmit";
import { Button, Dialog, ErrorState, FormError, Spinner } from "@/components/ui";

export function SummaryView({ summary }: { summary: Summary }) {
  return (
    <div className="space-y-3">
      {summary.vendors.map((v) => (
        <section key={v.vendor.id} aria-label={v.vendor.name} className="rounded-xl border border-border bg-surface shadow-card">
          <h3 className="flex justify-between gap-2 border-b border-border bg-surface px-3 py-2 text-sm font-semibold">
            <span>{v.vendor.name}</span>
            <span>{formatMoney(v.subtotal)}</span>
          </h3>
          <ul className="divide-y divide-border text-sm">
            {v.lines.map((l) => (
              <li key={l.product_id} className="flex justify-between gap-2 px-3 py-1.5">
                <span>
                  {l.product_name} × {l.quantity} <span className="text-muted">@ {formatMoney(l.unit_price)}</span>
                </span>
                <span>{formatMoney(l.subtotal)}</span>
              </li>
            ))}
          </ul>
        </section>
      ))}
      <p className="text-right font-semibold">Grand total {formatMoney(summary.grand_total)}</p>
    </div>
  );
}

function Body({ cartId, pendingCount, onClose, onStale }: { cartId: number; pendingCount: number; onClose: () => void; onStale: () => void }) {
  const router = useRouter();
  const { data, error, isLoading, mutate } = useApi<Summary>(`/carts/${cartId}/summary`);
  const { busy, error: submitError, run } = useSubmit();
  const blocked = pendingCount > 0;
  if (isLoading) return <Spinner />;
  if (error) return <ErrorState error={error} onRetry={() => mutate()} />;
  if (!data) return null;
  return (
    <div className="space-y-3">
      {blocked && (
        <p role="alert" className="rounded-md border border-danger px-3 py-2 text-sm text-danger">
          Checkout is blocked: {pendingCount} pending request{pendingCount === 1 ? "" : "s"} must be resolved or rejected first.
        </p>
      )}
      {data.vendors.length === 0 ? <p className="text-sm text-muted">The cart has no items to order.</p> : <SummaryView summary={data} />}
      <p className="text-sm text-muted">Checking out orders this cart for everyone and cannot be undone.</p>
      <FormError message={submitError} />
      <div className="flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>
          Cancel
        </Button>
        <Button
          disabled={busy || blocked || data.vendors.length === 0}
          onClick={async () => {
            let done = false;
            const ok = await run(async () => {
              try {
                await api.post(`/carts/${cartId}/checkout`);
                done = true;
              } catch (e) {
                if (e instanceof ApiError && (e.code === "requests_pending" || e.code === "cart_closed")) onStale();
                throw e;
              }
            });
            if (ok && done) router.push(`/admin/cart/${cartId}`);
          }}
        >
          {busy ? "Checking out…" : "Confirm checkout"}
        </Button>
      </div>
    </div>
  );
}

export function CheckoutDialog({
  cartId,
  pendingCount,
  open,
  onClose,
  onStale,
}: {
  cartId: number;
  pendingCount: number;
  open: boolean;
  onClose: () => void;
  onStale: () => void;
}) {
  return (
    <Dialog open={open} onClose={onClose} title="Check out" wide>
      {open && <Body cartId={cartId} pendingCount={pendingCount} onClose={onClose} onStale={onStale} />}
    </Dialog>
  );
}

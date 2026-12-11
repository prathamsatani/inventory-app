"use client";
import Link from "next/link";
import { useState } from "react";
import { api, useApi } from "@/lib/api/client";
import type { Summary, VendorNote } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";
import { useSession } from "@/lib/session";
import { useSubmit } from "@/lib/useSubmit";
import { Button, ErrorState, FormError, Input, Select, Spinner, Textarea, useToast } from "@/components/ui";
import { SummaryView } from "./CheckoutDialog";

const linkBtn = "inline-flex min-h-10 items-center rounded-md border border-border bg-surface px-4 py-2 text-sm font-medium";

function NoteForm({ cartId, vendors, onSaved }: { cartId: string; vendors: Summary["vendors"]; onSaved: () => void }) {
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const [vendorId, setVendorId] = useState(String(vendors[0]?.vendor.id ?? ""));
  const [ref, setRef] = useState("");
  const [note, setNote] = useState("");
  return (
    <form
      className="max-w-md space-y-3"
      onSubmit={async (e) => {
        e.preventDefault();
        const ok = await run(() =>
          api.post(`/carts/${cartId}/vendor-notes`, {
            vendor_id: Number(vendorId),
            vendor_order_ref: ref.trim() || undefined,
            note: note.trim() || undefined,
          }),
        );
        if (ok) {
          toast("Vendor note saved");
          setRef("");
          setNote("");
          onSaved();
        }
      }}
    >
      <Select label="Vendor" value={vendorId} onChange={(e) => setVendorId(e.target.value)} error={fields.vendor_id}>
        {vendors.map((v) => (
          <option key={v.vendor.id} value={v.vendor.id}>
            {v.vendor.name}
          </option>
        ))}
      </Select>
      <Input label="Order reference (optional)" value={ref} onChange={(e) => setRef(e.target.value)} error={fields.vendor_order_ref} />
      <Textarea label="Note (optional)" value={note} onChange={(e) => setNote(e.target.value)} error={fields.note} />
      <FormError message={error} />
      <Button type="submit" disabled={busy || (!ref.trim() && !note.trim())}>
        {busy ? "Saving…" : "Add vendor note"}
      </Button>
    </form>
  );
}

/** Post-checkout view of an ordered cart: summary, CSV exports, print link, vendor notes. */
export function OrderedCart({ cartId }: { cartId: string }) {
  const { can } = useSession();
  const summary = useApi<Summary>(`/carts/${cartId}/summary`);
  const notes = useApi<VendorNote[]>(`/carts/${cartId}/vendor-notes`);
  if (summary.isLoading) return <Spinner />;
  if (summary.error) return <ErrorState error={summary.error} onRetry={() => summary.mutate()} />;
  if (!summary.data) return null;
  const s = summary.data;
  const vendorName = (id: number) => s.vendors.find((v) => v.vendor.id === id)?.vendor.name ?? `Vendor #${id}`;
  return (
    <div className="space-y-4">
      <Link href="/admin/cart" className="text-sm underline">
        ← Cart management
      </Link>
      <div>
        <h1 className="text-2xl md:text-3xl">Cart #{s.cart_id} {s.status === "ordered" ? "ordered" : `(${s.status})`}</h1>
        {s.ordered_at && <p className="text-sm text-muted">Ordered {formatDateTime(s.ordered_at)}</p>}
      </div>
      <div className="flex flex-wrap gap-2">
        <a href={`/api/v1/carts/${s.cart_id}/summary.csv`} className={linkBtn}>
          Export CSV (all vendors)
        </a>
        <Link href={`/history/${s.cart_id}/print`} className={linkBtn}>
          Print summary
        </Link>
      </div>
      {s.vendors.length > 0 && (
        <ul className="flex flex-wrap gap-2 text-sm">
          {s.vendors.map((v) => (
            <li key={v.vendor.id}>
              <a href={`/api/v1/carts/${s.cart_id}/summary.csv?vendor_id=${v.vendor.id}`} className="underline">
                CSV: {v.vendor.name}
              </a>
            </li>
          ))}
        </ul>
      )}
      <SummaryView summary={s} />

      <section aria-labelledby="notes-h" className="space-y-3">
        <h2 id="notes-h" className="text-lg font-semibold">
          Vendor notes
        </h2>
        {notes.isLoading ? (
          <Spinner />
        ) : notes.error ? (
          <ErrorState error={notes.error} onRetry={() => notes.mutate()} />
        ) : !notes.data?.length ? (
          <p className="text-sm text-muted">No vendor notes yet.</p>
        ) : (
          <ul className="divide-y divide-border rounded-xl border border-border bg-surface shadow-card text-sm">
            {notes.data.map((n) => (
              <li key={n.id} className="p-3">
                <p className="font-medium">
                  {vendorName(n.vendor_id)}
                  {n.vendor_order_ref && ` · ${n.vendor_order_ref}`}
                </p>
                {n.note && <p>{n.note}</p>}
                <p className="text-muted">
                  {n.created_by.name} · {formatDateTime(n.created_at)}
                </p>
              </li>
            ))}
          </ul>
        )}
        {can("cart:checkout") && s.status === "ordered" && s.vendors.length > 0 && (
          <NoteForm cartId={cartId} vendors={s.vendors} onSaved={() => notes.mutate()} />
        )}
      </section>
    </div>
  );
}

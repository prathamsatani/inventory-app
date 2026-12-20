"use client";
import { useEffect, useState } from "react";
import { api, qs, useApi } from "@/lib/api/client";
import type { CartRef, Page, Product } from "@/lib/api/types";
import { formatMoney } from "@/lib/format";
import { useSubmit } from "@/lib/useSubmit";
import { Button, Dialog, EmptyState, ErrorState, FormError, Input, Spinner, Tabs, useToast } from "@/components/ui";
import { RequestForm } from "./RequestForm";

/** Where a product goes: "Groceries (Pooja)", or why it can't be added. */
function cartNote(p: Product) {
  if (!p.cart) return "No Admin looks after this shop yet";
  return `${p.cart.title} (${p.cart.owner.name})${p.cart.open_cart_id ? "" : " · not open right now"}`;
}

function CatalogTab({ onDone }: { onDone: (msg: string) => Promise<void> }) {
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  const [picked, setPicked] = useState<Product | null>(null);
  const { busy, error, fields, run } = useSubmit();
  useEffect(() => {
    const t = setTimeout(() => setDebounced(q.trim()), 300);
    return () => clearTimeout(t);
  }, [q]);
  const { data, error: loadError, isLoading, mutate } = useApi<Page<Product>>(`/products${qs({ q: debounced, limit: 20 })}`);
  return (
    <form
      className="space-y-3"
      onSubmit={async (e) => {
        e.preventDefault();
        if (!picked) return;
        const quantity = Number(new FormData(e.currentTarget).get("quantity"));
        await run(async () => {
          const r = await api.post<{ cart: CartRef }>("/items", {
            product_id: picked.id,
            quantity,
            expect_cart_id: picked.cart?.open_cart_id ?? undefined,
          });
          await onDone(`Added to ${r.cart.title ?? "the cart"}`);
        });
      }}
    >
      <FormError message={error} />
      <Input label="Search products" type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name or SKU" />
      <div aria-live="polite" className="max-h-60 overflow-y-auto rounded-md border border-border">
        {isLoading ? (
          <Spinner />
        ) : loadError ? (
          <ErrorState error={loadError} onRetry={() => mutate()} />
        ) : !data?.items.length ? (
          <EmptyState title="No matching products">Try another search, or request a new item.</EmptyState>
        ) : (
          <ul className="divide-y divide-border">
            {data.items.map((p) => (
              <li key={p.id}>
                <label className={`flex items-center gap-3 p-2 text-sm has-[:checked]:bg-primary/10 ${p.cart?.open_cart_id ? "cursor-pointer" : "text-muted"}`}>
                  <input type="radio" name="product" checked={picked?.id === p.id} disabled={!p.cart?.open_cart_id} onChange={() => setPicked(p)} />
                  <span className="flex-1">
                    {p.name}
                    <span className="block text-xs text-muted">
                      {p.vendor.name} · {cartNote(p)}
                    </span>
                  </span>
                  <span>{formatMoney(p.price)}</span>
                </label>
              </li>
            ))}
          </ul>
        )}
      </div>
      <Input label="Quantity" name="quantity" type="number" min={1} step={1} defaultValue={1} required error={fields.quantity ?? fields.product_id} />
      <div className="flex justify-end">
        <Button type="submit" disabled={busy || !picked}>
          {busy ? "Adding…" : picked ? `Add ${picked.name}` : "Select a product"}
        </Button>
      </div>
    </form>
  );
}

/** Add from catalog or submit a new item request. onDone refreshes the cart; errors bubble to the form. */
export function AddItemDialog({ open, onClose, onChanged }: { open: boolean; onClose: () => void; onChanged: () => Promise<void> }) {
  const [tab, setTab] = useState<"catalog" | "request">("catalog");
  const toast = useToast();
  const done = async (msg: string) => {
    await onChanged();
    toast(msg);
    onClose();
  };
  return (
    <Dialog open={open} onClose={onClose} title="Add an item" wide>
      <Tabs
        id="add"
        value={tab}
        onChange={setTab}
        tabs={[
          { value: "catalog", label: "From catalog" },
          { value: "request", label: "Not in the catalog" },
        ]}
      />
      <div id="add-panel" role="tabpanel" aria-labelledby={`add-tab-${tab}`} className="pt-4">
        {tab === "catalog" ? (
          <CatalogTab onDone={done} />
        ) : (
          <>
            <p className="mb-3 text-sm text-muted">Can’t find it? Pick its shop and price to add it straight to the cart, or choose “Not sure” and an admin will place it.</p>
            <RequestForm
              submitLabel="Add item"
              onSubmit={async (body) => {
                if (body.new_product) {
                  const r = await api.post<{ cart: CartRef }>("/items", body);
                  await done(`Added to ${r.cart.title ?? "the cart"}`);
                  return;
                }
                const r = await api.post<{ cart: CartRef | null }>("/requests", body);
                await done(r.cart ? `Requested in ${r.cart.title ?? "the cart"}` : "Request sent to the triage list");
              }}
            />
          </>
        )}
      </div>
    </Dialog>
  );
}

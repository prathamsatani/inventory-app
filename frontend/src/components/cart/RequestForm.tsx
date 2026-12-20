"use client";
import { useState } from "react";
import { useApi } from "@/lib/api/client";
import { useSubmit } from "@/lib/useSubmit";
import type { ItemRequest, Page, Vendor } from "@/lib/api/types";
import { Button, FormError, Input, Select, Textarea } from "@/components/ui";

const OPTIONAL = ["req_description", "req_brand", "req_url", "req_estimated_price", "req_notes"] as const;

/** Create/edit form for an item not in the catalog. onSubmit receives the API body; throw ApiError to show errors.
 * With a shop picked, it is a direct add (POST /items with new_product: name, price, link; no approval).
 * "Not sure" makes a request for the triage list; editing a request keeps the full request form. */
export function RequestForm({
  initial,
  submitLabel,
  onSubmit,
  onCancel,
}: {
  initial?: ItemRequest;
  submitLabel: string;
  onSubmit: (body: Record<string, unknown>) => Promise<void>;
  onCancel?: () => void;
}) {
  const { busy, error, fields, run } = useSubmit();
  const [onlyName, setOnlyName] = useState(!initial || initial.detail_score === 0);
  const val = (k: (typeof OPTIONAL)[number]) => initial?.[k] ?? "";
  const { data: vendors } = useApi<Page<Vendor>>(initial ? null : "/vendors?limit=200");
  const owned = vendors?.items.filter((v) => v.is_active && v.owner) ?? [];
  const [shop, setShop] = useState("");
  const direct = !initial && shop !== "";
  return (
    <form
      className="space-y-3"
      onChange={(e) => {
        const f = new FormData(e.currentTarget);
        setOnlyName(OPTIONAL.every((k) => !String(f.get(k) ?? "").trim()));
      }}
      onSubmit={async (e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        if (direct) {
          const url = f.get("req_url");
          const item: Record<string, unknown> = {
            vendor_id: Number(shop),
            name: String(f.get("req_name") ?? "").trim(),
            price: String(f.get("price") ?? "").trim(),
          };
          for (const [k, v] of [["url", url], ["brand", f.get("req_brand")], ["description", f.get("req_description")]] as const) {
            const t = String(v ?? "").trim();
            if (t) item[k] = t; // brand and description end up in the product's name
          }
          await run(() => onSubmit({ new_product: item, quantity: Number(f.get("quantity")) }));
          return;
        }
        const body: Record<string, unknown> = {
          req_name: String(f.get("req_name") ?? "").trim(),
          quantity: Number(f.get("quantity")),
        };
        if (!initial) body.vendor_id = f.get("vendor_id") ? Number(f.get("vendor_id")) : null;
        for (const k of OPTIONAL) {
          const v = String(f.get(k) ?? "").trim();
          if (initial) body[k] = v || null; // PATCH: empty clears the field
          else if (v) body[k] = v;
        }
        await run(() => onSubmit(body));
      }}
    >
      <FormError message={error} />
      <div className="grid gap-3 sm:grid-cols-[1fr_6rem]">
        <Input label="Item name" name="req_name" required defaultValue={initial?.req_name} placeholder="e.g. Whiteboard markers" error={fields.req_name ?? fields["new_product.name"]} />
        <Input label="Quantity" name="quantity" type="number" min={1} step={1} required defaultValue={initial?.quantity ?? 1} error={fields.quantity} />
      </div>
      <Textarea label="Description" name="req_description" defaultValue={val("req_description")} hint="Size, colour, model, e.g. “Assorted, chisel tip, pack of 12”." error={fields.req_description ?? fields["new_product.description"]} />
      <div className="grid gap-3 sm:grid-cols-2">
        <Input label="Brand" name="req_brand" defaultValue={val("req_brand")} hint="e.g. Expo" error={fields.req_brand ?? fields["new_product.brand"]} />
        {!initial && (
          <Select label="Shop" name="vendor_id" value={shop} onChange={(e) => setShop(e.target.value)} hint="The shop decides whose cart it goes to." error={fields.vendor_id ?? fields["new_product.vendor_id"]}>
            <option value="">Not sure (an Admin places it)</option>
            {owned.map((v) => (
              <option key={v.id} value={v.id}>
                {v.name} ({v.owner!.name}’s cart)
              </option>
            ))}
          </Select>
        )}
        <Input label="Link" name="req_url" type="url" defaultValue={val("req_url")} hint="Product page URL" error={fields.req_url ?? fields["new_product.url"]} />
        {direct ? (
          <Input label="Price (USD)" name="price" inputMode="decimal" required hint="Price each, e.g. 12.50" error={fields["new_product.price"]} />
        ) : (
          <Input label="Estimated price (USD)" name="req_estimated_price" inputMode="decimal" defaultValue={val("req_estimated_price")} hint="e.g. 12.50" error={fields.req_estimated_price} />
        )}
      </div>
      {!direct && <Textarea label="Notes" name="req_notes" defaultValue={val("req_notes")} error={fields.req_notes} />}
      {onlyName && !direct && (
        <p role="status" className="rounded-md bg-warning-bg px-3 py-2 text-sm text-warning-fg">
          Only the name is filled in. Adding a brand, link or price helps the admin find the right product faster.
        </p>
      )}
      <div className="flex justify-end gap-2">
        {onCancel && (
          <Button variant="secondary" onClick={onCancel}>
            Cancel
          </Button>
        )}
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : submitLabel}
        </Button>
      </div>
    </form>
  );
}

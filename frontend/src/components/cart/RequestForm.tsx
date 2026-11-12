"use client";
import { useState } from "react";
import { useSubmit } from "@/lib/useSubmit";
import type { ItemRequest } from "@/lib/api/types";
import { Button, FormError, Input, Textarea } from "@/components/ui";

const OPTIONAL = ["req_description", "req_brand", "req_url", "req_preferred_vendor", "req_estimated_price", "req_notes"] as const;

/** Create/edit form for an item request. onSubmit receives the API body; throw ApiError to show errors. */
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
        const body: Record<string, unknown> = {
          req_name: String(f.get("req_name") ?? "").trim(),
          quantity: Number(f.get("quantity")),
        };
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
        <Input label="Item name" name="req_name" required defaultValue={initial?.req_name} placeholder="e.g. Whiteboard markers" error={fields.req_name} />
        <Input label="Quantity" name="quantity" type="number" min={1} step={1} required defaultValue={initial?.quantity ?? 1} error={fields.quantity} />
      </div>
      <Textarea label="Description" name="req_description" defaultValue={val("req_description")} hint="Size, colour, model, e.g. “Assorted, chisel tip, pack of 12”." error={fields.req_description} />
      <div className="grid gap-3 sm:grid-cols-2">
        <Input label="Brand" name="req_brand" defaultValue={val("req_brand")} hint="e.g. Expo" error={fields.req_brand} />
        <Input label="Preferred vendor" name="req_preferred_vendor" defaultValue={val("req_preferred_vendor")} hint="e.g. Office Depot" error={fields.req_preferred_vendor} />
        <Input label="Link" name="req_url" type="url" defaultValue={val("req_url")} hint="Product page URL" error={fields.req_url} />
        <Input label="Estimated price (USD)" name="req_estimated_price" inputMode="decimal" defaultValue={val("req_estimated_price")} hint="e.g. 12.50" error={fields.req_estimated_price} />
      </div>
      <Textarea label="Notes" name="req_notes" defaultValue={val("req_notes")} error={fields.req_notes} />
      {onlyName && (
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

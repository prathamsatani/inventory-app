"use client";
import { useState } from "react";
import { ApiError, api, qs, useApi } from "@/lib/api/client";
import type { ItemRequest, Page, Product, Vendor } from "@/lib/api/types";
import { formatMoney } from "@/lib/format";
import { useSubmit } from "@/lib/useSubmit";
import { Button, Dialog, EmptyState, ErrorState, FormError, Input, Select, Spinner, Tabs, Textarea, useToast } from "@/components/ui";

/** cartId null: a request on the triage list (reject only). ownerId: the cart's owner, whose shops a
 * request can be resolved to (anything else is wrong_owner: move it instead). */
type Props = { cartId: number | null; ownerId?: number; request: ItemRequest | null; onClose: () => void; onDone: () => void };

function stale(e: unknown) {
  return e instanceof ApiError && (e.code === "cart_closed" || e.code === "not_pending" || e.code === "already_handled" || e.status === 404);
}

/** The stale-request toast: already_handled carries who acted (FR-REQ-9). */
function staleMessage(e: unknown) {
  return e instanceof ApiError && e.code === "already_handled" ? e.message : "This request was already handled or the cart closed.";
}

function Existing({ cartId, ownerId, request, onClose, onDone }: Props & { request: ItemRequest }) {
  const toast = useToast();
  const { busy, error, run } = useSubmit();
  const [draft, setDraft] = useState(request.req_name);
  const [q, setQ] = useState(request.req_name);
  const [pick, setPick] = useState<number | null>(null);
  const { data, error: loadErr, isLoading, mutate } = useApi<Page<Product>>(`/products${qs({ q, limit: 50 })}`);
  const items = data?.items.filter((p) => p.cart?.owner.id === ownerId) ?? [];
  return (
    <div className="space-y-3">
      <form
        className="flex items-end gap-2"
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          setQ(draft);
          setPick(null);
        }}
      >
        <div className="flex-1">
          <Input label="Search products" value={draft} onChange={(e) => setDraft(e.target.value)} />
        </div>
        <Button type="submit" variant="secondary">
          Search
        </Button>
      </form>
      {isLoading ? (
        <Spinner />
      ) : loadErr ? (
        <ErrorState error={loadErr} onRetry={() => mutate()} />
      ) : !items.length ? (
        <EmptyState title="No matching products in this cart’s shops">Try another search, create a new product, or move the request to another cart.</EmptyState>
      ) : (
        <fieldset className="max-h-60 divide-y divide-border overflow-y-auto rounded-xl border border-border bg-surface shadow-card">
          <legend className="sr-only">Matching products</legend>
          {items.map((p) => (
            <label key={p.id} className="flex cursor-pointer items-center gap-3 p-2 text-sm">
              <input type="radio" name="product" checked={pick === p.id} onChange={() => setPick(p.id)} />
              <span className="flex-1">
                {p.name} <span className="text-muted">· {p.vendor.name}</span>
              </span>
              <span>{formatMoney(p.price)}</span>
            </label>
          ))}
        </fieldset>
      )}
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>
          Cancel
        </Button>
        <Button
          disabled={busy || pick === null}
          onClick={async () => {
            const ok = await run(async () => {
              try {
                await api.post(`/carts/${cartId}/requests/${request.id}/resolve`, { product_id: pick });
              } catch (e) {
                if (stale(e)) {
                  toast(staleMessage(e), true);
                  onDone();
                  onClose();
                  return;
                }
                throw e;
              }
              toast("Request resolved");
            });
            if (ok) {
              onDone();
              onClose();
            }
          }}
        >
          {busy ? "Resolving…" : "Map to product"}
        </Button>
      </div>
    </div>
  );
}

const NEW_VENDOR = "new";

function NewProduct({ cartId, ownerId, request, onClose, onDone }: Props & { request: ItemRequest }) {
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const vendors = useApi<Page<Vendor>>("/vendors?limit=200");
  const [f, setF] = useState({
    name: request.req_name,
    price: request.req_estimated_price ?? "",
    weight: "",
    url: request.req_url ?? "",
    sku: "",
    vendor: request.req_vendor_id ? String(request.req_vendor_id) : "",
    v_name: "",
    v_email: "",
    v_phone: "",
    v_web: "",
  });
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  if (vendors.isLoading) return <Spinner />;
  if (vendors.error) return <ErrorState error={vendors.error} onRetry={() => vendors.mutate()} />;
  const own = vendors.data?.items.filter((v) => v.is_active && v.owner?.id === ownerId) ?? [];
  const vendor = (own.some((v) => String(v.id) === f.vendor) && f.vendor) || (own.length ? String(own[0].id) : NEW_VENDOR);
  const isNew = vendor === NEW_VENDOR;
  return (
    <form
      className="space-y-3"
      onSubmit={async (e) => {
        e.preventDefault();
        const product = {
          name: f.name.trim(),
          price: f.price.trim(),
          weight: f.weight.trim() || undefined,
          url: f.url.trim() || undefined,
          sku: f.sku.trim() || undefined,
        };
        const body = isNew
          ? {
              new_product: {
                ...product,
                new_vendor: {
                  name: f.v_name.trim(),
                  contact_email: f.v_email.trim() || undefined,
                  phone: f.v_phone.trim() || undefined,
                  website: f.v_web.trim() || undefined,
                },
              },
            }
          : { new_product: { ...product, vendor_id: Number(vendor) } };
        const ok = await run(async () => {
          try {
            await api.post(`/carts/${cartId}/requests/${request.id}/resolve`, body);
          } catch (err) {
            if (stale(err)) {
              toast(staleMessage(err), true);
              onDone();
              onClose();
              return;
            }
            throw err;
          }
          toast("Request resolved");
        });
        if (ok) {
          onDone();
          onClose();
        }
      }}
    >
      <Input label="Product name" required value={f.name} onChange={set("name")} error={fields["new_product.name"] ?? fields.name} />
      <div className="grid gap-3 sm:grid-cols-2">
        <Input label="Price" required inputMode="decimal" value={f.price} onChange={set("price")} error={fields["new_product.price"] ?? fields.price} />
        <Input label="Weight (optional)" value={f.weight} onChange={set("weight")} error={fields["new_product.weight"] ?? fields.weight} />
        <Input label="URL (optional)" type="url" value={f.url} onChange={set("url")} error={fields["new_product.url"] ?? fields.url} />
        <Input label="SKU (optional)" value={f.sku} onChange={set("sku")} error={fields["new_product.sku"] ?? fields.sku} />
      </div>
      <Select label="Vendor" value={vendor} onChange={set("vendor")}>
        {own.map((v) => (
          <option key={v.id} value={v.id}>
            {v.name}
          </option>
        ))}
        <option value={NEW_VENDOR}>+ New vendor…</option>
      </Select>
      {isNew && (
        <fieldset className="space-y-3 rounded-xl border border-border bg-surface shadow-card p-3">
          <legend className="px-1 text-sm font-medium">New vendor</legend>
          <Input label="Vendor name" required value={f.v_name} onChange={set("v_name")} error={fields["new_product.new_vendor.name"] ?? fields.name} />
          <Input label="Contact email (optional)" type="email" value={f.v_email} onChange={set("v_email")} />
          <Input label="Phone (optional)" value={f.v_phone} onChange={set("v_phone")} />
          <Input label="Website (optional)" type="url" value={f.v_web} onChange={set("v_web")} />
        </fieldset>
      )}
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={busy}>
          {busy ? "Creating…" : "Create product and resolve"}
        </Button>
      </div>
    </form>
  );
}

function ResolveBody(props: Props & { request: ItemRequest }) {
  const [tab, setTab] = useState<"existing" | "new">("existing");
  const r = props.request;
  return (
    <div className="space-y-3">
      <p className="text-sm">
        <strong>
          {r.req_name} × {r.quantity}
        </strong>{" "}
        <span className="text-muted">requested by {r.owner.name}</span>
      </p>
      <Tabs
        id="resolve"
        tabs={[
          { value: "existing", label: "Existing product" },
          { value: "new", label: "New product" },
        ]}
        value={tab}
        onChange={setTab}
      />
      <div id="resolve-panel" role="tabpanel" aria-labelledby={`resolve-tab-${tab}`} className="pt-2">
        {tab === "existing" ? <Existing {...props} /> : <NewProduct {...props} />}
      </div>
    </div>
  );
}

export function ResolveRequestDialog(props: Props) {
  return (
    <Dialog open={!!props.request} onClose={props.onClose} title="Resolve request" wide>
      {props.request && <ResolveBody {...props} request={props.request} />}
    </Dialog>
  );
}

function RejectBody({ cartId, request, onClose, onDone }: Props & { request: ItemRequest }) {
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const [reason, setReason] = useState("");
  return (
    <form
      className="space-y-3"
      onSubmit={async (e) => {
        e.preventDefault();
        const ok = await run(async () => {
          try {
            const base = cartId === null ? `/requests/triage/${request.id}` : `/carts/${cartId}/requests/${request.id}`;
            await api.post(`${base}/reject`, { reason: reason.trim() });
          } catch (err) {
            if (stale(err)) {
              toast(staleMessage(err), true);
              return;
            }
            throw err;
          }
          toast("Request rejected");
        });
        if (ok) {
          onDone();
          onClose();
        }
      }}
    >
      <p className="text-sm">
        Reject <strong>{request.req_name}</strong> requested by {request.owner.name}? They will be notified with your reason.
      </p>
      <Textarea label="Reason" required value={reason} onChange={(e) => setReason(e.target.value)} error={fields.reason} />
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" variant="danger" disabled={busy || !reason.trim()}>
          {busy ? "Rejecting…" : "Reject request"}
        </Button>
      </div>
    </form>
  );
}

export function RejectDialog(props: Props) {
  return (
    <Dialog open={!!props.request} onClose={props.onClose} title="Reject request">
      {props.request && <RejectBody {...props} request={props.request} />}
    </Dialog>
  );
}

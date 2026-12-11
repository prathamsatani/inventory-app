"use client";
import { useState } from "react";
import { api, qs, useApi } from "@/lib/api/client";
import type { ImportResult, Page, Product, Role, UserAdmin, Vendor } from "@/lib/api/types";
import { formatMoney } from "@/lib/format";
import { useSession } from "@/lib/session";
import { useSubmit } from "@/lib/useSubmit";
import { Button, ConfirmDialog, Dialog, EmptyState, ErrorState, FormError, Input, Select, Table, Tabs, Td, Th, useToast } from "@/components/ui";
import { Loading, PAGE_SIZE, Pager } from "./Pager";

const loginUrl = () => `/login?next=${encodeURIComponent(location.pathname)}`;
const s = (v: string) => v.trim() || null;

function ProductForm({ product, onClose, onSaved }: { product: Product | null; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const vendors = useApi<Page<Vendor>>("/vendors?limit=200");
  const [f, setF] = useState({
    name: product?.name ?? "",
    price: product?.price ?? "",
    weight: product?.weight ?? "",
    url: product?.url ?? "",
    sku: product?.sku ?? "",
    vendor_id: product ? String(product.vendor.id) : "",
  });
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  return (
    <form
      className="space-y-3"
      onSubmit={async (e) => {
        e.preventDefault();
        const body = { name: f.name.trim(), price: f.price.trim(), weight: s(f.weight), url: s(f.url), sku: s(f.sku), vendor_id: Number(f.vendor_id) };
        const ok = await run(() => (product ? api.patch(`/products/${product.id}`, body) : api.post("/products", body)));
        if (ok) {
          toast(product ? "Product saved" : "Product created");
          onSaved();
          onClose();
        }
      }}
    >
      <Input label="Name" required value={f.name} onChange={set("name")} error={fields.name} />
      <div className="grid gap-3 sm:grid-cols-2">
        <Input label="Price" required inputMode="decimal" value={f.price} onChange={set("price")} error={fields.price} />
        <Input label="Weight (optional)" value={f.weight} onChange={set("weight")} error={fields.weight} />
        <Input label="URL (optional)" type="url" value={f.url} onChange={set("url")} error={fields.url} />
        <Input label="SKU (optional)" value={f.sku} onChange={set("sku")} error={fields.sku} />
      </div>
      <Select label="Vendor" required value={f.vendor_id} onChange={set("vendor_id")} error={fields.vendor_id ?? (vendors.error ? vendors.error.message : undefined)}>
        <option value="">Select a vendor…</option>
        {vendors.data?.items.map((v) => (
          <option key={v.id} value={v.id}>
            {v.name}
          </option>
        ))}
      </Select>
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={busy || !f.vendor_id}>
          {busy ? "Saving…" : "Save"}
        </Button>
      </div>
    </form>
  );
}

function ImportCsv({ onDone }: { onDone: () => void }) {
  const { busy, error, run } = useSubmit();
  const [result, setResult] = useState<ImportResult | null>(null);
  const [file, setFile] = useState<File | null>(null);
  return (
    <section aria-labelledby="imp-h" className="space-y-3 rounded-xl border border-border bg-surface shadow-card p-3">
      <h2 id="imp-h" className="font-semibold">
        Import products from CSV
      </h2>
      <form
        className="space-y-3"
        onSubmit={async (e) => {
          e.preventDefault();
          if (!file) return;
          setResult(null);
          const ok = await run(async () => {
            const fd = new FormData();
            fd.append("file", file);
            const res = await fetch("/api/v1/products/import", { method: "POST", body: fd, credentials: "same-origin" });
            const data = await res.json().catch(() => null);
            if (res.status === 401) window.location.assign(loginUrl());
            if (!res.ok) throw new Error(data?.error?.message ?? `Import failed (${res.status})`);
            setResult(data as ImportResult);
          });
          if (ok) onDone();
        }}
      >
        <div className="space-y-1">
          <label htmlFor="imp-file" className="block text-sm font-medium">
            CSV file
          </label>
          <input id="imp-file" type="file" accept=".csv,text/csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} className="block text-sm" />
          <p className="text-xs text-muted">Header: name,vendor,price,weight,url,sku. Unknown vendors are created.</p>
        </div>
        <FormError message={error} />
        <Button type="submit" disabled={busy || !file}>
          {busy ? "Importing…" : "Import"}
        </Button>
      </form>
      {result && (
        <div aria-live="polite" className="space-y-2 text-sm">
          <p>
            Created <strong>{result.created}</strong>, updated <strong>{result.updated}</strong>, <strong>{result.errors.length}</strong> row error
            {result.errors.length === 1 ? "" : "s"}.
          </p>
          {result.errors.length > 0 && (
            <ul className="list-disc pl-5 text-danger">
              {result.errors.map((er, i) => (
                <li key={i}>
                  Row {er.row}: {er.message}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

function ProductsTab() {
  const toast = useToast();
  const [draft, setDraft] = useState({ q: "", vendor_id: "" });
  const [applied, setApplied] = useState(draft);
  const [inactive, setInactive] = useState(false);
  const [offset, setOffset] = useState(0);
  const [editing, setEditing] = useState<Product | "new" | null>(null);
  const [deactivating, setDeactivating] = useState<Product | null>(null);
  const vendors = useApi<Page<Vendor>>("/vendors?limit=200&include_inactive=true");
  const { data, error, isLoading, mutate } = useApi<Page<Product>>(
    `/products${qs({ ...applied, include_inactive: inactive, limit: PAGE_SIZE, offset })}`,
  );
  async function setActive(p: Product, is_active: boolean) {
    try {
      await api.patch(`/products/${p.id}`, { is_active });
      toast(is_active ? "Product activated" : "Product deactivated");
      await mutate();
    } catch (e) {
      toast(e instanceof Error ? e.message : "Something went wrong", true);
    }
  }
  return (
    <div className="space-y-4">
      <form
        className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 lg:items-end"
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          setApplied(draft);
          setOffset(0);
        }}
      >
        <Input label="Search" value={draft.q} onChange={(e) => setDraft({ ...draft, q: e.target.value })} />
        <Select label="Vendor" value={draft.vendor_id} onChange={(e) => setDraft({ ...draft, vendor_id: e.target.value })}>
          <option value="">All vendors</option>
          {vendors.data?.items.map((v) => (
            <option key={v.id} value={v.id}>
              {v.name}
            </option>
          ))}
        </Select>
        <label className="flex min-h-10 items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={inactive}
            onChange={(e) => {
              setInactive(e.target.checked);
              setOffset(0);
            }}
          />
          Include inactive
        </label>
        <div className="flex gap-2">
          <Button type="submit" variant="secondary">
            Apply
          </Button>
          <Button onClick={() => setEditing("new")}>New product</Button>
        </div>
      </form>
      {isLoading ? (
        <Loading />
      ) : error ? (
        <ErrorState error={error} onRetry={() => mutate()} />
      ) : !data?.items.length ? (
        <EmptyState title="No products match" />
      ) : (
        <>
          <Table caption="Products">
            <thead>
              <tr>
                <Th>Name</Th>
                <Th>Vendor</Th>
                <Th className="text-right">Price</Th>
                <Th>SKU</Th>
                <Th>Status</Th>
                <Th>
                  <span className="sr-only">Actions</span>
                </Th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((p) => (
                <tr key={p.id}>
                  <Td>{p.name}</Td>
                  <Td>{p.vendor.name}</Td>
                  <Td className="text-right">{formatMoney(p.price)}</Td>
                  <Td>{p.sku ?? "—"}</Td>
                  <Td>{p.is_active ? "Active" : "Inactive"}</Td>
                  <Td className="whitespace-nowrap text-right">
                    <Button variant="ghost" className="min-h-8 px-2 py-1" onClick={() => setEditing(p)} aria-label={`Edit ${p.name}`}>
                      Edit
                    </Button>
                    {p.is_active ? (
                      <Button variant="ghost" className="min-h-8 px-2 py-1 text-danger" onClick={() => setDeactivating(p)} aria-label={`Deactivate ${p.name}`}>
                        Deactivate
                      </Button>
                    ) : (
                      <Button variant="ghost" className="min-h-8 px-2 py-1" onClick={() => setActive(p, true)} aria-label={`Activate ${p.name}`}>
                        Activate
                      </Button>
                    )}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
          <Pager offset={offset} total={data.total} onChange={setOffset} />
        </>
      )}
      <ImportCsv onDone={() => mutate()} />
      <Dialog open={!!editing} onClose={() => setEditing(null)} title={editing === "new" ? "New product" : "Edit product"} wide>
        {editing && <ProductForm product={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={() => mutate()} />}
      </Dialog>
      <ConfirmDialog
        open={!!deactivating}
        title="Deactivate product"
        message={`Deactivate ${deactivating?.name ?? "this product"}? It can no longer be added to carts.`}
        confirmLabel="Deactivate"
        onClose={() => setDeactivating(null)}
        onConfirm={() => setActive(deactivating!, false)}
      />
    </div>
  );
}

function VendorForm({ vendor, onClose, onSaved }: { vendor: Vendor | null; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const [f, setF] = useState({
    name: vendor?.name ?? "",
    contact_email: vendor?.contact_email ?? "",
    phone: vendor?.phone ?? "",
    website: vendor?.website ?? "",
    notes: vendor?.notes ?? "",
  });
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  return (
    <form
      className="space-y-3"
      onSubmit={async (e) => {
        e.preventDefault();
        const body = { name: f.name.trim(), contact_email: s(f.contact_email), phone: s(f.phone), website: s(f.website), notes: s(f.notes) };
        const ok = await run(() => (vendor ? api.patch(`/vendors/${vendor.id}`, body) : api.post("/vendors", body)));
        if (ok) {
          toast(vendor ? "Vendor saved" : "Vendor created");
          onSaved();
          onClose();
        }
      }}
    >
      <Input label="Name" required value={f.name} onChange={set("name")} error={fields.name} />
      <Input label="Contact email (optional)" type="email" value={f.contact_email} onChange={set("contact_email")} error={fields.contact_email} />
      <Input label="Phone (optional)" value={f.phone} onChange={set("phone")} error={fields.phone} />
      <Input label="Website (optional)" type="url" value={f.website} onChange={set("website")} error={fields.website} />
      <Input label="Notes (optional)" value={f.notes} onChange={set("notes")} error={fields.notes} />
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : "Save"}
        </Button>
      </div>
    </form>
  );
}

function VendorsTab() {
  const toast = useToast();
  const [editing, setEditing] = useState<Vendor | "new" | null>(null);
  const [deactivating, setDeactivating] = useState<Vendor | null>(null);
  const { data, error, isLoading, mutate } = useApi<Page<Vendor>>("/vendors?include_inactive=true&limit=200");
  // vendor:assign holders (Superadmins) pick any active user whose role holds cart:create (FR-ADM-10).
  const assign = useSession().can("vendor:assign");
  const users = useApi<Page<UserAdmin>>(assign ? "/users?is_active=true&limit=200" : null);
  const roles = useApi<Role[]>(assign ? "/roles" : null);
  const owners = users.data?.items.filter((u) => roles.data?.find((r) => r.id === u.role.id)?.effective_permissions.includes("cart:create")) ?? [];
  async function setOwner(v: Vendor, owner_id: number | null) {
    try {
      await api.patch(`/vendors/${v.id}`, { owner_id });
      toast(owner_id ? "Owner changed" : "Vendor is now unowned");
      await mutate();
    } catch (e) {
      toast(e instanceof Error ? e.message : "Something went wrong", true);
    }
  }
  async function setActive(v: Vendor, is_active: boolean) {
    try {
      await api.patch(`/vendors/${v.id}`, { is_active });
      toast(is_active ? "Vendor activated" : "Vendor deactivated");
      await mutate();
    } catch (e) {
      toast(e instanceof Error ? e.message : "Something went wrong", true);
    }
  }
  return (
    <div className="space-y-4">
      <div className="flex justify-end">
        <Button onClick={() => setEditing("new")}>New vendor</Button>
      </div>
      {isLoading ? (
        <Loading />
      ) : error ? (
        <ErrorState error={error} onRetry={() => mutate()} />
      ) : !data?.items.length ? (
        <EmptyState title="No vendors yet" />
      ) : (
        <Table caption="Vendors">
          <thead>
            <tr>
              <Th>Name</Th>
              <Th>Contact</Th>
              <Th>Owner</Th>
              <Th>Status</Th>
              <Th>
                <span className="sr-only">Actions</span>
              </Th>
            </tr>
          </thead>
          <tbody>
            {data.items.map((v) => (
              <tr key={v.id}>
                <Td>{v.name}</Td>
                <Td>{[v.contact_email, v.phone].filter(Boolean).join(" · ") || "—"}</Td>
                <Td>
                  {assign ? (
                    <select
                      aria-label={`Owner of ${v.name}`}
                      className="rounded-md border border-border bg-surface px-2 py-1 text-sm"
                      value={v.owner?.id ?? ""}
                      onChange={(e) => setOwner(v, e.target.value ? Number(e.target.value) : null)}
                    >
                      <option value="">Unowned</option>
                      {v.owner && !owners.some((u) => u.id === v.owner!.id) && <option value={v.owner.id}>{v.owner.name}</option>}
                      {owners.map((u) => (
                        <option key={u.id} value={u.id}>
                          {u.fname} {u.lname}
                        </option>
                      ))}
                    </select>
                  ) : (
                    (v.owner?.name ?? <span className="text-warning-fg">Unowned</span>)
                  )}
                </Td>
                <Td>{v.is_active ? "Active" : "Inactive"}</Td>
                <Td className="whitespace-nowrap text-right">
                  <Button variant="ghost" className="min-h-8 px-2 py-1" onClick={() => setEditing(v)} aria-label={`Edit ${v.name}`}>
                    Edit
                  </Button>
                  {v.is_active ? (
                    <Button variant="ghost" className="min-h-8 px-2 py-1 text-danger" onClick={() => setDeactivating(v)} aria-label={`Deactivate ${v.name}`}>
                      Deactivate
                    </Button>
                  ) : (
                    <Button variant="ghost" className="min-h-8 px-2 py-1" onClick={() => setActive(v, true)} aria-label={`Activate ${v.name}`}>
                      Activate
                    </Button>
                  )}
                </Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      <Dialog open={!!editing} onClose={() => setEditing(null)} title={editing === "new" ? "New vendor" : "Edit vendor"}>
        {editing && <VendorForm vendor={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={() => mutate()} />}
      </Dialog>
      <ConfirmDialog
        open={!!deactivating}
        title="Deactivate vendor"
        message={`Deactivate ${deactivating?.name ?? "this vendor"}?`}
        confirmLabel="Deactivate"
        onClose={() => setDeactivating(null)}
        onConfirm={() => setActive(deactivating!, false)}
      />
    </div>
  );
}

export function CatalogScreen() {
  const [tab, setTab] = useState<"products" | "vendors">("products");
  return (
    <div className="space-y-4">
      <h1 className="text-2xl md:text-3xl">Catalog</h1>
      <Tabs
        id="catalog"
        tabs={[
          { value: "products", label: "Products" },
          { value: "vendors", label: "Vendors" },
        ]}
        value={tab}
        onChange={setTab}
      />
      <div id="catalog-panel" role="tabpanel" aria-labelledby={`catalog-tab-${tab}`}>
        {tab === "products" ? <ProductsTab /> : <VendorsTab />}
      </div>
    </div>
  );
}

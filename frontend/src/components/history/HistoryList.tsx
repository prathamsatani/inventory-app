"use client";
import Link from "next/link";
import { useState } from "react";
import { qs, useApi } from "@/lib/api/client";
import type { CartListItem, MyHistoryRow, Page, Product, UserRef, Vendor } from "@/lib/api/types";
import { formatDate, formatDateTime, formatMoney } from "@/lib/format";
import { Button, EmptyState, ErrorState, Input, Select, Skeleton, Table, Td, Th } from "@/components/ui";

const PAGE = 20;

/** Cart owners to filter by: today's vendor owners. ponytail: a past owner who no longer owns a vendor is
 * missing from the list; add a /users/owners endpoint if that matters. */
export function vendorOwners(vendors: Vendor[] | undefined): UserRef[] {
  const m = new Map<number, UserRef>();
  for (const v of vendors ?? []) if (v.owner) m.set(v.owner.id, v.owner);
  return [...m.values()].sort((a, b) => a.name.localeCompare(b.name));
}

function Pager({ offset, total, onChange }: { offset: number; total: number; onChange: (o: number) => void }) {
  if (total <= PAGE) return null;
  return (
    <nav aria-label="Pagination" className="flex items-center justify-between text-sm">
      <Button variant="secondary" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - PAGE))}>
        Previous
      </Button>
      <span>
        {offset + 1}–{Math.min(offset + PAGE, total)} of {total}
      </span>
      <Button variant="secondary" disabled={offset + PAGE >= total} onClick={() => onChange(offset + PAGE)}>
        Next
      </Button>
    </nav>
  );
}

const Loading = () => (
  <div className="space-y-2" role="status" aria-label="Loading">
    <Skeleton className="h-10" />
    <Skeleton className="h-10" />
    <Skeleton className="h-10" />
  </div>
);

function Mine() {
  const [offset, setOffset] = useState(0);
  const { data, error, isLoading, mutate } = useApi<Page<MyHistoryRow>>(`/me/history${qs({ limit: PAGE, offset })}`);
  if (isLoading) return <Loading />;
  if (error) return <ErrorState error={error} onRetry={() => mutate()} />;
  if (!data?.items.length) return <EmptyState title="You have no ordered items yet" />;
  return (
    <div className="space-y-3">
      <Table stack caption="My ordered items">
        <thead>
          <tr>
            <Th>Cart</Th>
            <Th>Ordered</Th>
            <Th>Item</Th>
            <Th>Vendor</Th>
            <Th className="text-right">Qty</Th>
            <Th className="text-right">Unit price</Th>
            <Th className="text-right">Subtotal</Th>
          </tr>
        </thead>
        <tbody>
          {data.items.map((r, idx) => (
            <tr key={`${r.cart.id}-${idx}`}>
              <Td>
                <Link href={`/history/${r.cart.id}`} className="underline">
                  {r.cart.title ?? `Cart #${r.cart.id}`}
                </Link>
              </Td>
              <Td>{formatDate(r.cart.ordered_at)}</Td>
              <Td>{r.product_name}</Td>
              <Td>{r.vendor_name}</Td>
              <Td className="text-right">{r.quantity}</Td>
              <Td className="text-right">{formatMoney(r.unit_price)}</Td>
              <Td className="text-right">{formatMoney(r.subtotal)}</Td>
            </tr>
          ))}
        </tbody>
      </Table>
      <Pager offset={offset} total={data.total} onChange={setOffset} />
    </div>
  );
}

function All() {
  const [draft, setDraft] = useState({ from: "", to: "", vendor_id: "", product_id: "", owner_id: "" });
  const [applied, setApplied] = useState(draft);
  const [offset, setOffset] = useState(0);
  const vendors = useApi<Page<Vendor>>("/vendors?limit=200");
  const products = useApi<Page<Product>>("/products?limit=200");
  const { data, error, isLoading, mutate } = useApi<Page<CartListItem>>(
    `/carts${qs({ status: "ordered", ...applied, limit: PAGE, offset })}`,
  );
  const set = (k: keyof typeof draft) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setDraft({ ...draft, [k]: e.target.value });
  return (
    <div className="space-y-4">
      <form
        className="grid gap-3 sm:grid-cols-2 lg:grid-cols-6 lg:items-end"
        onSubmit={(e) => {
          e.preventDefault();
          setApplied(draft);
          setOffset(0);
        }}
      >
        <Input label="From" type="date" value={draft.from} onChange={set("from")} />
        <Input label="To" type="date" value={draft.to} onChange={set("to")} />
        <Select label="Vendor" value={draft.vendor_id} onChange={set("vendor_id")}>
          <option value="">All vendors</option>
          {vendors.data?.items.map((v) => (
            <option key={v.id} value={v.id}>
              {v.name}
            </option>
          ))}
        </Select>
        <Select label="Cart owner" value={draft.owner_id} onChange={set("owner_id")}>
          <option value="">All owners</option>
          {vendorOwners(vendors.data?.items).map((u) => (
            <option key={u.id} value={u.id}>
              {u.name}
            </option>
          ))}
        </Select>
        <Select label="Product" value={draft.product_id} onChange={set("product_id")}>
          <option value="">All products</option>
          {products.data?.items.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </Select>
        <Button type="submit">Apply filters</Button>
      </form>
      {isLoading ? (
        <Loading />
      ) : error ? (
        <ErrorState error={error} onRetry={() => mutate()} />
      ) : !data?.items.length ? (
        <EmptyState title="No ordered carts match" />
      ) : (
        <>
          <Table stack caption="Ordered carts">
            <thead>
              <tr>
                <Th>Cart</Th>
                <Th>Owner</Th>
                <Th>Ordered</Th>
                <Th>By</Th>
                <Th className="text-right">Items</Th>
                <Th className="text-right">Total</Th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((c) => (
                <tr key={c.id}>
                  <Td>
                    <Link href={`/history/${c.id}`} className="underline">
                      {c.title ?? `Cart #${c.id}`}
                    </Link>
                  </Td>
                  <Td>{c.owner.name}</Td>
                  <Td>{formatDateTime(c.ordered_at)}</Td>
                  <Td>{c.ordered_by?.name ?? "—"}</Td>
                  <Td className="text-right">{c.item_count}</Td>
                  <Td className="text-right">{formatMoney(c.total_cost)}</Td>
                </tr>
              ))}
            </tbody>
          </Table>
          <Pager offset={offset} total={data.total} onChange={setOffset} />
        </>
      )}
    </div>
  );
}

export function HistoryList({ mine }: { mine: boolean }) {
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-2xl md:text-3xl">{mine ? "My history" : "History"}</h1>
        <Link href={mine ? "/history" : "/history?mine=1"} className="text-sm underline">
          {mine ? "All ordered carts" : "My history"}
        </Link>
      </div>
      {mine ? <Mine /> : <All />}
    </div>
  );
}

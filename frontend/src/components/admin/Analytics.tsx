"use client";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { qs, useApi } from "@/lib/api/client";
import type { BasketRow, OwnerSpendRow, Page, ParticipationRow, SuggestionRow, TopProductRow, TrendRow, Vendor, VendorSpendRow } from "@/lib/api/types";
import { vendorOwners } from "@/components/history/HistoryList";
import { formatMoney } from "@/lib/format";
import { Button, EmptyState, ErrorState, Input, Select, Table, Td, Th } from "@/components/ui";
import { Loading } from "./Pager";

type Params = Record<string, string | number | undefined>;

const axis = { tick: { fill: "var(--muted)", fontSize: 12 }, stroke: "var(--border)" };
const tip = {
  contentStyle: { background: "var(--surface)", border: "1px solid var(--border)", borderRadius: 10, boxShadow: "var(--shadow-pop)", color: "var(--foreground)", fontSize: 13 },
  labelStyle: { color: "var(--foreground)" },
};
const num = (v: string) => Number(v); // chart plotting only; displayed values come from the API strings
const pct = (v: number) => `${(v * 100).toFixed(2)}%`;

/** Fetches `/analytics/<path>`, handles loading/error/empty, and offers a CSV link with the same params. */
function Panel<T extends { items: unknown[] }>({
  id,
  title,
  path,
  params,
  controls,
  note,
  children,
}: {
  id: string;
  title: string;
  path: string;
  params: Params;
  controls?: React.ReactNode;
  note?: (d: T) => React.ReactNode;
  children: (d: T) => React.ReactNode;
}) {
  const { data, error, isLoading, mutate } = useApi<T>(`/analytics/${path}${qs(params)}`);
  return (
    <section aria-labelledby={`${id}-h`} className="space-y-3 rounded-xl border border-border bg-surface p-4 shadow-card sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id={`${id}-h`} className="text-lg font-semibold">
          {title}
        </h2>
        <a href={`/api/v1/analytics/${path}${qs({ ...params, format: "csv" })}`} className="text-sm underline">
          Download CSV<span className="sr-only"> for {title}</span>
        </a>
      </div>
      {controls}
      {isLoading ? (
        <Loading />
      ) : error ? (
        <ErrorState error={error} onRetry={() => mutate()} />
      ) : !data?.items.length ? (
        <EmptyState title="No data for this selection" />
      ) : (
        <>
          {note?.(data)}
          {children(data)}
        </>
      )}
    </section>
  );
}

function Toggle<T extends string>({ label, value, onChange, options }: { label: string; value: T; onChange: (v: T) => void; options: { value: T; label: string }[] }) {
  return (
    <div className="max-w-xs">
      <Select label={label} value={value} onChange={(e) => onChange(e.target.value as T)}>
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </Select>
    </div>
  );
}

/** Chart plus a collapsible data table as the text alternative. */
function Figure({ label, table, children }: { label: string; table: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="space-y-2">
      <figure>
        <div role="img" aria-label={label} className="h-64 w-full">
          <ResponsiveContainer width="100%" height="100%">
            {children as React.ReactElement}
          </ResponsiveContainer>
        </div>
        <figcaption className="mt-1 text-xs text-muted">{label}</figcaption>
      </figure>
      <details className="text-sm">
        <summary className="cursor-pointer underline">View data as table</summary>
        <div className="mt-2">{table}</div>
      </details>
    </div>
  );
}

function Trends({ range }: { range: Params }) {
  const [bucket, setBucket] = useState<"month" | "cart">("month");
  return (
    <Panel<{ items: TrendRow[] }>
      id="trends"
      title="Spend and quantity trends"
      path="trends"
      params={{ ...range, bucket }}
      controls={
        <Toggle label="Group by" value={bucket} onChange={setBucket} options={[{ value: "month", label: "Month" }, { value: "cart", label: "Cart" }]} />
      }
    >
      {(d) => (
        <Figure
          label={`Line chart of spend and quantity per ${bucket}`}
          table={
            <Table flat caption="Trends">
              <thead>
                <tr>
                  <Th>{bucket === "month" ? "Month" : "Cart"}</Th>
                  <Th className="text-right">Spend</Th>
                  <Th className="text-right">Quantity</Th>
                  <Th className="text-right">Products</Th>
                  <Th className="text-right">Contributors</Th>
                </tr>
              </thead>
              <tbody>
                {d.items.map((r) => (
                  <tr key={r.bucket}>
                    <Td>{r.label}</Td>
                    <Td className="text-right">{formatMoney(r.spend)}</Td>
                    <Td className="text-right">{r.quantity}</Td>
                    <Td className="text-right">{r.distinct_products}</Td>
                    <Td className="text-right">{r.distinct_contributors}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          }
        >
          <LineChart data={d.items.map((r) => ({ label: r.label, spend: num(r.spend), quantity: r.quantity }))}>
            <CartesianGrid stroke="var(--border)" vertical={false} />
            <XAxis dataKey="label" {...axis} />
            <YAxis yAxisId="spend" {...axis} />
            <YAxis yAxisId="qty" orientation="right" {...axis} />
            <Tooltip {...tip} formatter={(v, n) => (n === "Spend" ? formatMoney(String(v)) : String(v))} />
            <Legend />
            <Line yAxisId="spend" type="monotone" dataKey="spend" name="Spend" stroke="var(--primary)" strokeWidth={2} />
            <Line yAxisId="qty" type="monotone" dataKey="quantity" name="Quantity" stroke="var(--success)" strokeWidth={2} strokeDasharray="5 3" />
          </LineChart>
        </Figure>
      )}
    </Panel>
  );
}

function TopProducts({ range }: { range: Params }) {
  const [by, setBy] = useState<"quantity" | "spend">("quantity");
  return (
    <Panel<{ items: TopProductRow[] }>
      id="top"
      title="Top products"
      path="top-products"
      params={{ ...range, by, limit: 10 }}
      controls={<Toggle label="Rank by" value={by} onChange={setBy} options={[{ value: "quantity", label: "Quantity" }, { value: "spend", label: "Spend" }]} />}
    >
      {(d) => (
        <Figure
          label={`Bar chart of top products by ${by}`}
          table={
            <Table flat caption="Top products">
              <thead>
                <tr>
                  <Th>Product</Th>
                  <Th className="text-right">Quantity</Th>
                  <Th className="text-right">Spend</Th>
                </tr>
              </thead>
              <tbody>
                {d.items.map((r) => (
                  <tr key={r.product_id}>
                    <Td>{r.product_name}</Td>
                    <Td className="text-right">{r.quantity}</Td>
                    <Td className="text-right">{formatMoney(r.spend)}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          }
        >
          <BarChart data={d.items.map((r) => ({ name: r.product_name, value: by === "spend" ? num(r.spend) : r.quantity }))} layout="vertical" margin={{ left: 16 }}>
            <CartesianGrid stroke="var(--border)" vertical={false} />
            <XAxis type="number" {...axis} />
            <YAxis type="category" dataKey="name" width={110} {...axis} />
            <Tooltip {...tip} cursor={{ fill: "var(--surface-2)" }} formatter={(v) => (by === "spend" ? formatMoney(String(v)) : String(v))} />
            <Bar dataKey="value" name={by === "spend" ? "Spend" : "Quantity"} fill="var(--primary)" radius={[6, 6, 0, 0]} />
          </BarChart>
        </Figure>
      )}
    </Panel>
  );
}

function Vendors({ range }: { range: Params }) {
  return (
    <Panel<{ items: VendorSpendRow[] }> id="vendors" title="Spend by vendor" path="vendors" params={range}>
      {(d) => (
        <Figure
          label="Bar chart of spend by vendor"
          table={
            <Table flat caption="Spend by vendor">
              <thead>
                <tr>
                  <Th>Vendor</Th>
                  <Th className="text-right">Spend</Th>
                  <Th className="text-right">Quantity</Th>
                </tr>
              </thead>
              <tbody>
                {d.items.map((r) => (
                  <tr key={r.vendor_id}>
                    <Td>{r.vendor_name}</Td>
                    <Td className="text-right">{formatMoney(r.spend)}</Td>
                    <Td className="text-right">{r.quantity}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          }
        >
          <BarChart data={d.items.map((r) => ({ name: r.vendor_name, spend: num(r.spend) }))}>
            <CartesianGrid stroke="var(--border)" vertical={false} />
            <XAxis dataKey="name" {...axis} />
            <YAxis {...axis} />
            <Tooltip {...tip} cursor={{ fill: "var(--surface-2)" }} formatter={(v) => formatMoney(String(v))} />
            <Bar dataKey="spend" name="Spend" fill="var(--primary)" radius={[6, 6, 0, 0]} />
          </BarChart>
        </Figure>
      )}
    </Panel>
  );
}

function Basket({ range }: { range: Params }) {
  const [draft, setDraft] = useState({ min_support: "0.1", min_confidence: "0.3" });
  const [applied, setApplied] = useState(draft);
  const [unit, setUnit] = useState<"cart" | "user">("cart");
  return (
    <Panel<{ baskets: number; items: BasketRow[] }>
      id="basket"
      title="Market basket"
      path="basket"
      params={{ ...range, ...applied, unit }}
      note={(d) => <p className="text-sm text-muted">Based on {d.baskets} baskets. “A → B”: buyers of A also buy B.</p>}
      controls={
        <form
          className="grid gap-3 sm:grid-cols-4 sm:items-end"
          onSubmit={(e) => {
            e.preventDefault();
            setApplied(draft);
          }}
        >
          <Input label="Min support (0–1)" type="number" min={0} max={1} step={0.01} value={draft.min_support} onChange={(e) => setDraft({ ...draft, min_support: e.target.value })} />
          <Input label="Min confidence (0–1)" type="number" min={0} max={1} step={0.01} value={draft.min_confidence} onChange={(e) => setDraft({ ...draft, min_confidence: e.target.value })} />
          <Select label="Unit" value={unit} onChange={(e) => setUnit(e.target.value as "cart" | "user")}>
            <option value="cart">Cart</option>
            <option value="user">User</option>
          </Select>
          <Button type="submit" variant="secondary">
            Apply
          </Button>
        </form>
      }
    >
      {(d) => (
        <Table flat caption="Market basket associations">
          <thead>
            <tr>
              <Th>A → B</Th>
              <Th className="text-right">Support</Th>
              <Th className="text-right">Confidence</Th>
              <Th className="text-right">Lift</Th>
            </tr>
          </thead>
          <tbody>
            {d.items.map((r) => (
              <tr key={`${r.a.id}-${r.b.id}`}>
                <Td>
                  {r.a.name} → {r.b.name}
                </Td>
                <Td className="text-right">{pct(r.support)}</Td>
                <Td className="text-right">{pct(r.confidence)}</Td>
                <Td className="text-right">{r.lift.toFixed(2)}</Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
    </Panel>
  );
}

function Owners({ range }: { range: Params }) {
  return (
    <Panel<{ items: OwnerSpendRow[] }> id="owners" title="Spend by cart owner" path="owners" params={range}>
      {(d) => (
        <Figure
          label="Bar chart of spend by cart owner"
          table={
            <Table flat caption="Spend by cart owner">
              <thead>
                <tr>
                  <Th>Owner</Th>
                  <Th className="text-right">Carts</Th>
                  <Th className="text-right">Spend</Th>
                  <Th className="text-right">Quantity</Th>
                </tr>
              </thead>
              <tbody>
                {d.items.map((r) => (
                  <tr key={r.owner.id}>
                    <Td>{r.owner.name}</Td>
                    <Td className="text-right">{r.carts}</Td>
                    <Td className="text-right">{formatMoney(r.spend)}</Td>
                    <Td className="text-right">{r.quantity}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          }
        >
          <BarChart data={d.items.map((r) => ({ name: r.owner.name, spend: num(r.spend) }))}>
            <CartesianGrid stroke="var(--border)" vertical={false} />
            <XAxis dataKey="name" {...axis} />
            <YAxis {...axis} />
            <Tooltip {...tip} cursor={{ fill: "var(--surface-2)" }} formatter={(v) => formatMoney(String(v))} />
            <Bar dataKey="spend" name="Spend" fill="var(--primary)" radius={[6, 6, 0, 0]} />
          </BarChart>
        </Figure>
      )}
    </Panel>
  );
}

function Participation({ range }: { range: Params }) {
  return (
    <Panel<{ items: ParticipationRow[] }> id="part" title="Participation" path="participation" params={range}>
      {(d) => (
        <Table flat caption="Participation by user">
          <thead>
            <tr>
              <Th>User</Th>
              <Th className="text-right">Carts</Th>
              <Th className="text-right">Items</Th>
            </tr>
          </thead>
          <tbody>
            {d.items.map((r) => (
              <tr key={r.user.id}>
                <Td>{r.user.name}</Td>
                <Td className="text-right">{r.carts}</Td>
                <Td className="text-right">{r.items}</Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
    </Panel>
  );
}

function Suggestions({ range }: { range: Params }) {
  return (
    <Panel<{ items: SuggestionRow[] }> id="sugg" title="Suggestions" path="suggestions" params={range}>
      {(d) => (
        <ul className="divide-y divide-border text-sm">
          {d.items.map((r) => (
            <li key={r.product_id} className="flex justify-between gap-2 py-2">
              <span>
                {r.product_name} <span className="text-muted">· {r.vendor_name}</span>
              </span>
              <span className="text-muted">ordered in {r.carts_ordered_in} carts</span>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

export function Analytics() {
  const [draft, setDraft] = useState({ from: "", to: "", owner_id: "" });
  const [range, setRange] = useState<Params>({});
  const vendors = useApi<Page<Vendor>>("/vendors?limit=200");
  return (
    <div className="space-y-4">
      <h1 className="text-2xl md:text-3xl">Analytics</h1>
      <p className="text-sm text-muted">Based on ordered carts only.</p>
      <form
        className="grid gap-3 sm:grid-cols-4 sm:items-end"
        onSubmit={(e) => {
          e.preventDefault();
          setRange({ from: draft.from || undefined, to: draft.to || undefined, owner_id: draft.owner_id || undefined });
        }}
      >
        <Input label="From" type="date" value={draft.from} onChange={(e) => setDraft({ ...draft, from: e.target.value })} />
        <Input label="To" type="date" value={draft.to} onChange={(e) => setDraft({ ...draft, to: e.target.value })} />
        <Select label="Cart owner" value={draft.owner_id} onChange={(e) => setDraft({ ...draft, owner_id: e.target.value })}>
          <option value="">All owners</option>
          {vendorOwners(vendors.data?.items).map((u) => (
            <option key={u.id} value={u.id}>
              {u.name}
            </option>
          ))}
        </Select>
        <Button type="submit">Apply filters</Button>
      </form>
      <Trends range={range} />
      <TopProducts range={range} />
      <Vendors range={range} />
      <Owners range={range} />
      <Basket range={range} />
      <Participation range={range} />
      <Suggestions range={range} />
    </div>
  );
}

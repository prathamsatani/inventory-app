"use client";
import Link from "next/link";
import { useApi } from "@/lib/api/client";
import type { Summary } from "@/lib/api/types";
import { formatDateTime, formatMoney } from "@/lib/format";
import { Button, EmptyState, ErrorState, Spinner, Table, Td, Th } from "@/components/ui";

/** Per-vendor order summary (order:export). A 403 shows the ErrorState "no access" message. */
export function PrintSummary({ cartId }: { cartId: string }) {
  const { data, error, isLoading, mutate } = useApi<Summary>(`/carts/${cartId}/summary`);
  if (isLoading) return <Spinner />;
  if (error) return <ErrorState error={error} onRetry={() => mutate()} />;
  if (!data) return null;
  return (
    <div className="space-y-6">
      <div className="no-print flex flex-wrap items-center gap-2">
        <Link href={`/history/${cartId}`} className="mr-auto text-sm underline">
          ← Back to cart
        </Link>
        <a href={`/api/v1/carts/${cartId}/summary.csv`} download className="rounded-md border border-border bg-surface px-4 py-2 text-sm font-medium">
          Download CSV
        </a>
        <Button onClick={() => window.print()}>Print / Save as PDF</Button>
      </div>
      <header>
        <h1 className="text-2xl md:text-3xl">Order summary, cart #{data.cart_id}</h1>
        <p className="text-sm">{data.ordered_at ? `Ordered ${formatDateTime(data.ordered_at)}` : `Status: ${data.status}`}</p>
      </header>
      {data.vendors.length === 0 && <EmptyState title="No items in this cart" />}
      {data.vendors.map((v) => (
        <section key={v.vendor.id} className="break-inside-avoid">
          <h2 className="mb-1 flex justify-between text-lg font-semibold">
            <span>{v.vendor.name}</span>
            <span>{formatMoney(v.subtotal)}</span>
          </h2>
          <Table flat caption={`${v.vendor.name} order lines`}>
            <thead>
              <tr>
                <Th>Product</Th>
                <Th className="text-right">Qty</Th>
                <Th className="text-right">Unit price</Th>
                <Th className="text-right">Subtotal</Th>
              </tr>
            </thead>
            <tbody>
              {v.lines.map((l) => (
                <tr key={l.product_id}>
                  <Td>{l.product_name}</Td>
                  <Td className="text-right">{l.quantity}</Td>
                  <Td className="text-right">{formatMoney(l.unit_price)}</Td>
                  <Td className="text-right">{formatMoney(l.subtotal)}</Td>
                </tr>
              ))}
            </tbody>
          </Table>
        </section>
      ))}
      <p className="text-right text-lg font-bold">Grand total {formatMoney(data.grand_total)}</p>
    </div>
  );
}

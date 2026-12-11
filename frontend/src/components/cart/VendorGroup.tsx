import type { CartItem, CartVendorGroup } from "@/lib/api/types";
import { formatMoney } from "@/lib/format";
import { Table, Td, Th } from "@/components/ui";

/**
 * One vendor's items: table at >=640px, cards below. Read-only unless render props are given
 * (renderQty replaces the quantity cell, renderActions adds the actions column).
 */
export function VendorGroup({
  group,
  renderQty,
  renderActions,
}: {
  group: CartVendorGroup;
  renderQty?: (i: CartItem) => React.ReactNode;
  renderActions?: (i: CartItem) => React.ReactNode;
}) {
  const qty = (i: CartItem) => (renderQty ? renderQty(i) : i.quantity);
  return (
    <section aria-label={group.vendor.name} className="rounded-xl border border-border bg-surface shadow-card">
      <h3 className="flex justify-between gap-2 border-b border-border px-4 py-3 font-semibold">
        <span>{group.vendor.name}</span>
        <span>Subtotal {formatMoney(group.subtotal)}</span>
      </h3>
      <div className="hidden sm:block">
        <Table flat caption={`${group.vendor.name} items`}>
          <thead>
            <tr>
              <Th>Item</Th>
              <Th>Owner</Th>
              <Th>Qty</Th>
              <Th className="text-right">Price</Th>
              <Th className="text-right">Subtotal</Th>
              {renderActions && <Th><span className="sr-only">Actions</span></Th>}
            </tr>
          </thead>
          <tbody>
            {group.items.map((i) => (
              <tr key={i.id}>
                <Td>{i.product.name}</Td>
                <Td>{i.owner.name}</Td>
                <Td>{qty(i)}</Td>
                <Td className="text-right">{formatMoney(i.product.price)}</Td>
                <Td className="text-right">{formatMoney(i.subtotal)}</Td>
                {renderActions && <Td className="text-right">{renderActions(i)}</Td>}
              </tr>
            ))}
          </tbody>
        </Table>
      </div>
      <ul className="divide-y divide-border sm:hidden">
        {group.items.map((i) => (
          <li key={i.id} className="space-y-1 p-3 text-sm">
            <p className="font-medium">{i.product.name}</p>
            <p className="text-muted">
              {i.owner.name} · {formatMoney(i.product.price)} each
            </p>
            <div className="flex items-center justify-between gap-2">
              <span>Qty: {qty(i)}</span>
              <span className="font-medium">{formatMoney(i.subtotal)}</span>
            </div>
            {renderActions && <div className="flex justify-end">{renderActions(i)}</div>}
          </li>
        ))}
      </ul>
    </section>
  );
}

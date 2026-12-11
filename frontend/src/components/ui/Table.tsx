import type { HTMLAttributes, TdHTMLAttributes, ThHTMLAttributes } from "react";

/**
 * Thin styled wrappers: <Table caption="..."><thead><tr><Th>..</Th></tr></thead><tbody><tr><Td>..</Td></tr></tbody></Table>
 * Renders in its own card; `flat` drops the card (for tables already inside one).
 * `stack` turns rows into compact cards below 640px (first cell as the title, the rest as a wrapped meta line).
 */
export function Table({
  caption,
  flat,
  stack,
  className = "",
  children,
  ...p
}: { caption: string; flat?: boolean; stack?: boolean } & HTMLAttributes<HTMLTableElement>) {
  return (
    <div className={`overflow-x-auto ${flat ? "" : "rounded-xl border border-border bg-surface shadow-card"}`}>
      <table className={`w-full border-collapse text-left text-sm ${stack ? "stack" : ""} ${className}`} {...p}>
        <caption className="sr-only">{caption}</caption>
        {children}
      </table>
    </div>
  );
}
export const Th = ({ className = "", ...p }: ThHTMLAttributes<HTMLTableCellElement>) => (
  <th
    scope="col"
    className={`whitespace-nowrap border-b border-border bg-surface-2 px-4 py-2.5 text-xs font-medium uppercase tracking-wide text-muted ${className}`}
    {...p}
  />
);
export const Td = ({ className = "", ...p }: TdHTMLAttributes<HTMLTableCellElement>) => (
  <td className={`border-b border-border px-4 py-3 [tr:last-child>&]:border-b-0 ${className}`} {...p} />
);

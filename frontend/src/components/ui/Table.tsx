import type { HTMLAttributes, TdHTMLAttributes, ThHTMLAttributes } from "react";

/** Thin styled wrappers: <Table caption="..."><thead><tr><Th>..</Th></tr></thead><tbody><tr><Td>..</Td></tr></tbody></Table> */
export function Table({ caption, className = "", children, ...p }: { caption: string } & HTMLAttributes<HTMLTableElement>) {
  return (
    <div className="overflow-x-auto">
      <table className={`w-full border-collapse text-left text-sm ${className}`} {...p}>
        <caption className="sr-only">{caption}</caption>
        {children}
      </table>
    </div>
  );
}
export const Th = ({ className = "", ...p }: ThHTMLAttributes<HTMLTableCellElement>) => (
  <th scope="col" className={`border-b border-border px-3 py-2 font-semibold ${className}`} {...p} />
);
export const Td = ({ className = "", ...p }: TdHTMLAttributes<HTMLTableCellElement>) => (
  <td className={`border-b border-border px-3 py-2 ${className}`} {...p} />
);

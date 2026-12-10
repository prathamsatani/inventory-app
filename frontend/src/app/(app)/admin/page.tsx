import Link from "next/link";
import { getMe } from "@/lib/api/server";

const LINKS = [
  { href: "/admin/cart", perm: "cart:create", title: "Cart management", text: "Open a cart, resolve requests, check out." },
  { href: "/admin/catalog", perm: "catalog:manage", title: "Catalog", text: "Products, vendors and CSV import." },
  { href: "/admin/members", perm: "user:approve", title: "Members", text: "Approve or deny people who asked to join on WhatsApp." },
  { href: "/admin/analytics", perm: "analytics:view", title: "Analytics", text: "Spend trends, top products and market basket." },
];

export default async function AdminHome() {
  const me = await getMe();
  const links = LINKS.filter((l) => me.permissions.includes(l.perm));
  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-bold">Admin</h1>
      <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {links.map((l) => (
          <li key={l.href}>
            <Link href={l.href} className="block h-full rounded-lg border border-border bg-surface p-4 hover:bg-border/40">
              <span className="font-semibold underline">{l.title}</span>
              <span className="mt-1 block text-sm text-muted">{l.text}</span>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}

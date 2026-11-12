import Link from "next/link";
import { getMe } from "@/lib/api/server";

const LINKS = [
  { href: "/superadmin/users", perm: "user:manage", title: "Users", text: "Search users, change roles and permissions." },
  { href: "/superadmin/roles", perm: "rbac:manage", title: "Roles", text: "Role hierarchy and permission sets." },
  { href: "/superadmin/audit", perm: "audit:read", title: "Audit log", text: "Who changed what, and when." },
];

export default async function SuperadminHome() {
  const me = await getMe();
  const links = LINKS.filter((l) => me.permissions.includes(l.perm));
  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-bold">Superadmin</h1>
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

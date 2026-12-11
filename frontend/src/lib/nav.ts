import type { IconName } from "@/components/ui/Icon";

export type NavLink = { href: string; perm: string; title: string; text: string; icon: IconName };

/** Admin and Superadmin pages: drive the hub tiles and the sidebar sub-links. A section shows if any of its links is permitted. */
export const ADMIN_LINKS: NavLink[] = [
  { href: "/admin/cart", perm: "cart:create", title: "Cart management", text: "Your cart, the triage list and the other open carts.", icon: "cart" },
  { href: "/admin/vendors", perm: "cart:create", title: "My vendors", text: "The shops whose items go to your cart; claim or release them.", icon: "store" },
  { href: "/admin/catalog", perm: "catalog:manage", title: "Catalog", text: "Products, vendors and CSV import.", icon: "box" },
  { href: "/admin/members", perm: "user:approve", title: "Members", text: "Approve or deny people who asked to join on WhatsApp.", icon: "users" },
  { href: "/admin/analytics", perm: "analytics:view", title: "Analytics", text: "Spend trends, top products and market basket.", icon: "chart" },
];

export const SUPERADMIN_LINKS: NavLink[] = [
  { href: "/superadmin/users", perm: "user:manage", title: "Users", text: "Search users, change roles and permissions.", icon: "users" },
  { href: "/superadmin/roles", perm: "rbac:manage", title: "Roles", text: "Role hierarchy and permission sets.", icon: "key" },
  { href: "/superadmin/audit", perm: "audit:read", title: "Audit log", text: "Who changed what, and when.", icon: "list" },
];

export const allowed = (links: NavLink[], perms: string[]) => links.filter((l) => perms.includes(l.perm));

import { notFound } from "next/navigation";
import { getMe } from "@/lib/api/server";

export default async function AdminLayout({ children }: { children: React.ReactNode }) {
  const me = await getMe();
  if (!["cart:create", "analytics:view", "catalog:manage", "user:approve"].some((p) => me.permissions.includes(p))) notFound();
  return children;
}

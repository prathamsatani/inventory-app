import { notFound } from "next/navigation";
import { getMe } from "@/lib/api/server";

export default async function SuperadminLayout({ children }: { children: React.ReactNode }) {
  const me = await getMe();
  if (!["rbac:manage", "user:manage", "audit:read"].some((p) => me.permissions.includes(p))) notFound();
  return children;
}

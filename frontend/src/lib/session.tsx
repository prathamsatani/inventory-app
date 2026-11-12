"use client";
import { createContext, useContext, useMemo } from "react";
import type { Me } from "@/lib/api/types";

type Session = { me: Me; can: (perm: string) => boolean };
const Ctx = createContext<Session | null>(null);

/** Provided by (app)/layout.tsx with the server-fetched Me. */
export function SessionProvider({ me, children }: { me: Me; children: React.ReactNode }) {
  const value = useMemo(() => ({ me, can: (p: string) => me.permissions.includes(p) }), [me]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

/** `const { me, can } = useSession()`; can("cart:create") hides/shows controls (UI hint only, API enforces). */
export function useSession() {
  const s = useContext(Ctx);
  if (!s) throw new Error("useSession outside SessionProvider");
  return s;
}

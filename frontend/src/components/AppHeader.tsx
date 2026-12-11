"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api/client";
import { useSession } from "@/lib/session";
import { NotificationList, useUnreadCount } from "@/components/notifications";

function Bell() {
  const [open, setOpen] = useState(false);
  const count = useUnreadCount();
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const key = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    const click = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    document.addEventListener("keydown", key);
    document.addEventListener("mousedown", click);
    return () => {
      document.removeEventListener("keydown", key);
      document.removeEventListener("mousedown", click);
    };
  }, [open]);
  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        aria-expanded={open}
        aria-controls="notif-panel"
        onClick={() => setOpen((o) => !o)}
        className="relative rounded-md px-3 py-2 text-sm hover:bg-border/40"
      >
        Notifications
        {count > 0 && (
          <span className="ml-1 rounded-full bg-danger px-1.5 py-0.5 text-xs font-bold text-white">
            {count}
            <span className="sr-only"> unread</span>
          </span>
        )}
      </button>
      {open && (
        <div
          id="notif-panel"
          className="absolute right-0 z-40 mt-1 max-h-[70vh] w-[min(22rem,calc(100vw-1rem))] overflow-y-auto rounded-lg border border-border bg-background p-3 shadow-lg"
        >
          <NotificationList limit={8} onNavigate={() => setOpen(false)} />
          <Link href="/notifications" className="mt-2 block text-center text-sm underline" onClick={() => setOpen(false)}>
            See all
          </Link>
        </div>
      )}
    </div>
  );
}

export function AppHeader() {
  const { me, can } = useSession();
  const path = usePathname();
  const links = [
    { href: "/", label: "Carts" },
    { href: "/history", label: "History" },
    { href: "/profile", label: "Profile" },
    ...(can("cart:create") || can("analytics:view") || can("catalog:manage") ? [{ href: "/admin", label: "Admin" }] : []),
    ...(can("rbac:manage") || can("user:manage") ? [{ href: "/superadmin", label: "Superadmin" }] : []),
  ];
  const active = (h: string) => (h === "/" ? path === "/" : path.startsWith(h));
  return (
    <header className="no-print border-b border-border bg-surface">
      <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-x-2 gap-y-1 px-4 py-2">
        <span className="mr-2 font-bold">Shared Cart</span>
        <nav aria-label="Main" className="flex flex-wrap items-center gap-1">
          {links.map((l) => (
            <Link
              key={l.href}
              href={l.href}
              aria-current={active(l.href) ? "page" : undefined}
              className={`rounded-md px-3 py-2 text-sm hover:bg-border/40 ${active(l.href) ? "font-semibold underline" : ""}`}
            >
              {l.label}
            </Link>
          ))}
          <Bell />
        </nav>
        <div className="ml-auto flex items-center gap-2 text-sm">
          <span className="hidden text-muted sm:inline">{me.fname}</span>
          <button
            type="button"
            className="rounded-md border border-border px-3 py-2 hover:bg-border/40"
            onClick={async () => {
              await api.post("/auth/logout").catch(() => {});
              // eslint-disable-next-line @next/next/no-location-assign-relative-destination
              window.location.href = "/login"; // hard nav clears the SWR cache
            }}
          >
            Log out
          </button>
        </div>
      </div>
    </header>
  );
}

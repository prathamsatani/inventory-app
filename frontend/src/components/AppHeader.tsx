"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api/client";
import { useSession } from "@/lib/session";
import { ADMIN_LINKS, SUPERADMIN_LINKS, allowed, type NavLink } from "@/lib/nav";
import { NotificationList, useUnreadCount } from "@/components/notifications";
import { Icon, type IconName } from "@/components/ui";

type Item = { href: string; label: string; icon: IconName; children?: NavLink[] };

async function logout() {
  await api.post("/auth/logout").catch(() => {});
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.href = "/login"; // hard nav clears the SWR cache
}

function Wordmark() {
  return (
    <Link href="/" className="flex items-center gap-2">
      <span aria-hidden className="grid size-8 place-items-center rounded-lg bg-primary text-primary-fg">
        <Icon name="cart" className="size-[18px]" />
      </span>
      <span className="font-serif text-lg font-medium tracking-tight">Shared Cart</span>
    </Link>
  );
}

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
    <div ref={ref} className="sm:relative">
      <button
        type="button"
        aria-expanded={open}
        aria-controls="notif-panel"
        aria-label={count > 0 ? `Notifications, ${count} unread` : "Notifications"}
        onClick={() => setOpen((o) => !o)}
        className="relative grid size-10 place-items-center rounded-full text-muted hover:bg-surface-2 hover:text-foreground aria-expanded:bg-surface-2"
      >
        <Icon name="bell" />
        {count > 0 && (
          <span aria-hidden className="absolute right-1 top-1 min-w-[18px] rounded-full bg-primary px-1 text-center text-[11px] font-semibold leading-[18px] text-primary-fg ring-2 ring-background">
            {count > 99 ? "99+" : count}
          </span>
        )}
      </button>
      {open && (
        <div
          id="notif-panel"
          className="fixed inset-x-3 top-16 z-40 max-h-[70dvh] overflow-y-auto rounded-2xl border border-border bg-surface p-4 shadow-pop sm:absolute sm:inset-x-auto sm:right-0 sm:top-full sm:mt-2 sm:w-[22rem]"
        >
          <p className="mb-2 font-serif text-lg">Notifications</p>
          <NotificationList limit={8} onNavigate={() => setOpen(false)} />
          <Link
            href="/notifications"
            className="mt-3 block rounded-[10px] bg-surface-2 py-2 text-center text-sm font-medium hover:text-primary-ink"
            onClick={() => setOpen(false)}
          >
            See all
          </Link>
        </div>
      )}
    </div>
  );
}

export function AppHeader() {
  const { me } = useSession();
  const path = usePathname();
  const admin = allowed(ADMIN_LINKS, me.permissions);
  const superadmin = allowed(SUPERADMIN_LINKS, me.permissions);
  const items: Item[] = [
    { href: "/", label: "Carts", icon: "cart" },
    { href: "/history", label: "History", icon: "clock" },
    ...(admin.length ? [{ href: "/admin", label: "Admin", icon: "grid" as const, children: admin }] : []),
    ...(superadmin.length ? [{ href: "/superadmin", label: "Superadmin", icon: "shield" as const, children: superadmin }] : []),
    { href: "/profile", label: "Profile", icon: "user" },
  ];
  const active = (h: string) => (h === "/" ? path === "/" : path === h || path.startsWith(h + "/"));
  const initial = (me.fname || "?").charAt(0).toUpperCase();

  return (
    <>
      {/* Desktop sidebar */}
      <aside className="no-print fixed inset-y-0 left-0 z-30 hidden w-64 flex-col border-r border-border bg-background lg:flex">
        <div className="px-5 py-5">
          <Wordmark />
        </div>
        <nav aria-label="Main" className="flex-1 space-y-0.5 overflow-y-auto px-3">
          {items.map((it) => (
            <div key={it.href}>
              <Link
                href={it.href}
                aria-current={active(it.href) && path === it.href ? "page" : undefined}
                className={`flex items-center gap-3 rounded-[10px] px-3 py-2 text-sm font-medium transition-colors ${
                  active(it.href) ? "bg-primary-soft text-primary-ink" : "text-foreground/80 hover:bg-surface-2 hover:text-foreground"
                }`}
              >
                <Icon name={it.icon} className="size-[18px]" />
                {it.label}
              </Link>
              {it.children && (
                <ul className="my-1 ml-[1.375rem] space-y-0.5 border-l border-border pl-3">
                  {it.children.map((c) => (
                    <li key={c.href}>
                      <Link
                        href={c.href}
                        aria-current={active(c.href) ? "page" : undefined}
                        className={`block rounded-lg px-2.5 py-1.5 text-[13px] ${
                          active(c.href) ? "font-medium text-primary-ink" : "text-muted hover:bg-surface-2 hover:text-foreground"
                        }`}
                      >
                        {c.title}
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ))}
        </nav>
        <div className="flex items-center gap-3 border-t border-border p-4">
          <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-full bg-surface-2 font-medium">
            {initial}
          </span>
          <span className="min-w-0 flex-1">
            <span className="block truncate text-sm font-medium">
              {me.fname} {me.lname}
            </span>
            <span className="block truncate text-xs text-muted">{me.role.name}</span>
          </span>
          <button type="button" onClick={logout} aria-label="Log out" title="Log out" className="grid size-9 place-items-center rounded-full text-muted hover:bg-surface-2 hover:text-foreground">
            <Icon name="logout" className="size-[18px]" />
          </button>
        </div>
      </aside>

      {/* Top bar: wordmark on phones, bell everywhere */}
      <header className="no-print sticky top-0 z-20 border-b border-border/70 bg-background/85 pt-[env(safe-area-inset-top)] backdrop-blur-md lg:ml-64">
        <div className="mx-auto flex h-14 max-w-6xl items-center gap-2 px-4 md:px-8">
          <div className="lg:hidden">
            <Wordmark />
          </div>
          <div className="ml-auto flex items-center gap-1">
            <Bell />
            <button type="button" onClick={logout} aria-label="Log out" className="grid size-10 place-items-center rounded-full text-muted hover:bg-surface-2 hover:text-foreground lg:hidden">
              <Icon name="logout" />
            </button>
          </div>
        </div>
      </header>

      {/* Phone tab bar */}
      <nav
        aria-label="Main"
        className="no-print fixed inset-x-0 bottom-0 z-30 border-t border-border bg-background/95 pb-[env(safe-area-inset-bottom)] backdrop-blur-md lg:hidden"
      >
        <ul className="mx-auto flex max-w-md">
          {items.map((it) => (
            <li key={it.href} className="flex-1">
              <Link
                href={it.href}
                aria-current={active(it.href) && path === it.href ? "page" : undefined}
                className={`flex min-h-14 flex-col items-center justify-center gap-0.5 text-[11px] font-medium ${active(it.href) ? "text-primary-ink" : "text-muted"}`}
              >
                <span className={`grid h-7 w-12 place-items-center rounded-full transition-colors ${active(it.href) ? "bg-primary-soft" : ""}`}>
                  <Icon name={it.icon} className="size-5" />
                </span>
                {it.label}
              </Link>
            </li>
          ))}
        </ul>
      </nav>
    </>
  );
}

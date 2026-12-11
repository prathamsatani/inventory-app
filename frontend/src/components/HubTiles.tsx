import Link from "next/link";
import { Icon } from "@/components/ui";
import type { NavLink } from "@/lib/nav";

/** Section home: one tile per permitted page. */
export function HubTiles({ title, links }: { title: string; links: NavLink[] }) {
  return (
    <div className="space-y-5">
      <h1 className="text-2xl md:text-3xl">{title}</h1>
      <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {links.map((l) => (
          <li key={l.href}>
            <Link
              href={l.href}
              className="group flex h-full items-start gap-3 rounded-xl border border-border bg-surface p-4 shadow-card transition hover:-translate-y-0.5 hover:border-primary/30 hover:shadow-pop"
            >
              <span className="grid size-10 shrink-0 place-items-center rounded-lg bg-primary-soft text-primary-ink">
                <Icon name={l.icon} />
              </span>
              <span className="min-w-0 flex-1">
                <span className="flex items-center justify-between gap-2 font-medium">
                  {l.title}
                  <Icon name="chevron" className="size-4 text-muted transition group-hover:translate-x-0.5 group-hover:text-primary" />
                </span>
                <span className="mt-1 block text-sm text-muted">{l.text}</span>
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}

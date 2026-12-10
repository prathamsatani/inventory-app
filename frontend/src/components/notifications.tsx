"use client";
import Link from "next/link";
import { useSWRConfig } from "swr";
import { api, useApi } from "@/lib/api/client";
import type { AppNotification, Page } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";
import { Button, EmptyState, ErrorState, Spinner, useToast } from "@/components/ui";

const COUNT_KEY = "/notifications/unread-count";

/** Unread count, polled every 30 s. */
export function useUnreadCount() {
  const { data } = useApi<{ count: number }>(COUNT_KEY, { refreshInterval: 30_000 });
  return data?.count ?? 0;
}

// Only states worth showing; pending/sending/skipped stay quiet.
const WHATSAPP: Partial<Record<AppNotification["channel_status"], string>> = {
  sent: "sent",
  delivered: "delivered",
  read: "read",
  failed: "not delivered",
};

function link(n: AppNotification) {
  // Carts are the only entity we deep-link to; ordered carts live under history.
  return n.entity_type === "cart" && n.entity_id ? `/history/${n.entity_id}` : null;
}

/** Notification list with mark read / mark all read. Used in the bell dropdown and on /notifications. */
export function NotificationList({ limit, onNavigate }: { limit: number; onNavigate?: () => void }) {
  const key = `/notifications?limit=${limit}`;
  const { data, error, isLoading, mutate } = useApi<Page<AppNotification>>(key);
  const { mutate: global } = useSWRConfig();
  const toast = useToast();

  async function act(fn: () => Promise<unknown>) {
    try {
      await fn();
      await Promise.all([mutate(), global(COUNT_KEY)]);
    } catch (e) {
      toast(e instanceof Error ? e.message : "Failed", true);
    }
  }

  if (isLoading) return <Spinner />;
  if (error) return <ErrorState error={error} onRetry={() => mutate()} />;
  if (!data?.items.length) return <EmptyState title="No notifications" />;
  const anyUnread = data.items.some((n) => !n.read_at);
  return (
    <div>
      {anyUnread && (
        <div className="mb-2 flex justify-end">
          <Button variant="ghost" onClick={() => act(() => api.post("/notifications/read-all"))}>
            Mark all read
          </Button>
        </div>
      )}
      <ul className="divide-y divide-border">
        {data.items.map((n) => {
          const href = link(n);
          return (
            <li key={n.id} className="flex items-start gap-3 py-2">
              <span
                aria-hidden
                className={`mt-2 size-2 shrink-0 rounded-full ${n.read_at ? "bg-transparent" : "bg-primary"}`}
              />
              <div className="min-w-0 flex-1 text-sm">
                <p className={n.read_at ? "text-muted" : "font-medium"}>
                  {n.read_at ? "" : <span className="sr-only">Unread: </span>}
                  {n.message}
                </p>
                <p className="text-xs text-muted">
                  {formatDateTime(n.created_at)}
                  {WHATSAPP[n.channel_status] && ` · WhatsApp: ${WHATSAPP[n.channel_status]}`}
                  {href && (
                    <>
                      {" · "}
                      <Link href={href} className="underline" onClick={onNavigate}>
                        View cart
                      </Link>
                    </>
                  )}
                </p>
              </div>
              {!n.read_at && (
                <Button variant="ghost" className="min-h-8 px-2 py-1 text-xs" onClick={() => act(() => api.post(`/notifications/${n.id}/read`))}>
                  Mark read
                </Button>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

import { ApiError } from "@/lib/api/client";
import { Button } from "./Button";

export function EmptyState({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="rounded-xl border border-dashed border-border bg-surface/60 px-6 py-10 text-center">
      <div aria-hidden className="mx-auto mb-3 grid size-11 place-items-center rounded-full bg-primary-soft text-primary-ink">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className="size-5">
          <path d="M4 7h16M4 12h16M4 17h10" />
        </svg>
      </div>
      <p className="font-serif text-lg">{title}</p>
      {children && <div className="mt-2 text-sm text-muted">{children}</div>}
    </div>
  );
}

/** Error panel with optional Retry. Pass the caught/SWR error; ApiError messages are shown as-is. */
export function ErrorState({ error, onRetry }: { error?: unknown; onRetry?: () => void }) {
  const msg = error instanceof ApiError || error instanceof Error ? error.message : "Something went wrong.";
  const forbidden = error instanceof ApiError && error.status === 403;
  return (
    <div role="alert" className="rounded-xl border border-danger/25 bg-danger-soft p-6 text-center">
      <p className="font-medium text-danger">{forbidden ? "You don't have access to this." : "Could not load data"}</p>
      <p className="mt-1 text-sm text-muted">{msg}</p>
      {onRetry && !forbidden && (
        <Button variant="secondary" className="mt-3" onClick={onRetry}>
          Retry
        </Button>
      )}
    </div>
  );
}

export function Spinner({ label = "Loading…" }: { label?: string }) {
  return (
    <div role="status" className="flex items-center justify-center gap-2 p-8 text-sm text-muted">
      <span className="size-4 animate-spin rounded-full border-2 border-border border-t-primary" />
      {label}
    </div>
  );
}

/** Grey placeholder block for skeleton loading, e.g. <Skeleton className="h-6 w-40" />. */
export function Skeleton({ className = "" }: { className?: string }) {
  return <div aria-hidden className={`animate-pulse rounded-lg bg-surface-2 ${className}`} />;
}

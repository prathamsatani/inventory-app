import { Button } from "@/components/ui";

export const PAGE_SIZE = 20;

export function Pager({ offset, total, onChange }: { offset: number; total: number; onChange: (o: number) => void }) {
  if (total <= PAGE_SIZE) return null;
  return (
    <nav aria-label="Pagination" className="flex items-center justify-between text-sm">
      <Button variant="secondary" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - PAGE_SIZE))}>
        Previous
      </Button>
      <span>
        {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
      </span>
      <Button variant="secondary" disabled={offset + PAGE_SIZE >= total} onClick={() => onChange(offset + PAGE_SIZE)}>
        Next
      </Button>
    </nav>
  );
}

export const Loading = () => (
  <div className="space-y-2" role="status" aria-label="Loading">
    <div aria-hidden className="h-10 animate-pulse rounded bg-surface-2" />
    <div aria-hidden className="h-10 animate-pulse rounded bg-surface-2" />
    <div aria-hidden className="h-10 animate-pulse rounded bg-surface-2" />
  </div>
);

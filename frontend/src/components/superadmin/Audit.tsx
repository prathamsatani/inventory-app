"use client";
import { useState } from "react";
import { qs, useApi } from "@/lib/api/client";
import type { AuditEntry, Page } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";
import { Button, EmptyState, ErrorState, Input, Table, Td, Th } from "@/components/ui";
import { Loading, PAGE_SIZE, Pager } from "@/components/admin/Pager";

const json = (v: unknown) => JSON.stringify(v, null, 2);

function Diff({ e }: { e: AuditEntry }) {
  if (e.before == null && e.after == null) return <span className="text-muted">—</span>;
  return (
    <details>
      <summary className="cursor-pointer underline">
        View<span className="sr-only"> before/after for audit entry {e.id}</span>
      </summary>
      <div className="mt-2 grid gap-2 lg:grid-cols-2">
        <div>
          <p className="text-xs font-semibold">Before</p>
          <pre className="max-h-60 overflow-auto rounded bg-surface p-2 text-xs">{e.before == null ? "—" : json(e.before)}</pre>
        </div>
        <div>
          <p className="text-xs font-semibold">After</p>
          <pre className="max-h-60 overflow-auto rounded bg-surface p-2 text-xs">{e.after == null ? "—" : json(e.after)}</pre>
        </div>
      </div>
    </details>
  );
}

export function Audit() {
  const [draft, setDraft] = useState({ actor_id: "", action: "", entity_type: "", from: "", to: "" });
  const [applied, setApplied] = useState(draft);
  const [offset, setOffset] = useState(0);
  const { data, error, isLoading, mutate } = useApi<Page<AuditEntry>>(`/audit${qs({ ...applied, limit: PAGE_SIZE, offset })}`);
  const set = (k: keyof typeof draft) => (e: React.ChangeEvent<HTMLInputElement>) => setDraft({ ...draft, [k]: e.target.value });
  return (
    <div className="space-y-4">
      <h1 className="text-2xl md:text-3xl">Audit log</h1>
      <form
        className="grid gap-3 sm:grid-cols-2 lg:grid-cols-6 lg:items-end"
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          setApplied(draft);
          setOffset(0);
        }}
      >
        <Input label="Actor ID" type="number" min={1} value={draft.actor_id} onChange={set("actor_id")} />
        <Input label="Action" value={draft.action} onChange={set("action")} placeholder="cart.checked_out" />
        <Input label="Entity type" value={draft.entity_type} onChange={set("entity_type")} />
        <Input label="From" type="date" value={draft.from} onChange={set("from")} />
        <Input label="To" type="date" value={draft.to} onChange={set("to")} />
        <Button type="submit">Apply filters</Button>
      </form>
      {isLoading ? (
        <Loading />
      ) : error ? (
        <ErrorState error={error} onRetry={() => mutate()} />
      ) : !data?.items.length ? (
        <EmptyState title="No audit entries match" />
      ) : (
        <>
          <Table caption="Audit log">
            <thead>
              <tr>
                <Th>When</Th>
                <Th>Actor</Th>
                <Th>Action</Th>
                <Th>Entity</Th>
                <Th>Changes</Th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((a) => (
                <tr key={a.id} className="align-top">
                  <Td className="whitespace-nowrap">{formatDateTime(a.created_at)}</Td>
                  <Td>{a.actor?.name ?? "System"}</Td>
                  <Td>{a.action}</Td>
                  <Td>
                    {a.entity_type}
                    {a.entity_id != null && ` #${a.entity_id}`}
                  </Td>
                  <Td>
                    <Diff e={a} />
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
          <Pager offset={offset} total={data.total} onChange={setOffset} />
        </>
      )}
    </div>
  );
}

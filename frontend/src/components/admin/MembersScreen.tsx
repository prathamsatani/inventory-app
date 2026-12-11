"use client";
import { useState } from "react";
import { api, useApi } from "@/lib/api/client";
import type { JoinRequest, Page } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";
import { Button, EmptyState, ErrorState, Table, Td, Th, useToast } from "@/components/ui";
import { Loading, PAGE_SIZE, Pager } from "@/components/admin/Pager";

/** Join requests from WhatsApp (FR-ONB-6/7). The first decision wins: a 409 means another Admin was faster. */
function RequestTable({ status }: { status: "pending" | "denied" }) {
  const toast = useToast();
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState<number | null>(null);
  const { data, error, isLoading, mutate } = useApi<Page<JoinRequest>>(
    `/users/join-requests?status=${status}&limit=${PAGE_SIZE}&offset=${offset}`,
  );
  async function act(r: JoinRequest, action: "approve" | "deny" | "clear-denial", done: string) {
    setBusy(r.id);
    try {
      await api.post(`/users/${r.id}/${action}`);
      toast(`${r.fname} ${r.lname}: ${done}`);
    } catch (e) {
      toast(e instanceof Error ? e.message : "Failed", true);
    } finally {
      setBusy(null);
      await mutate();
    }
  }
  if (isLoading) return <Loading />;
  if (error) return <ErrorState error={error} onRetry={() => mutate()} />;
  if (!data?.items.length)
    return <EmptyState title={status === "pending" ? "Nobody is waiting" : "No denied numbers"} />;
  return (
    <>
      <Table stack caption={status === "pending" ? "Waiting for approval" : "Denied"}>
        <thead>
          <tr>
            <Th>Name</Th>
            <Th>WhatsApp</Th>
            <Th>Asked</Th>
            <Th>
              <span className="sr-only">Actions</span>
            </Th>
          </tr>
        </thead>
        <tbody>
          {data.items.map((r) => (
            <tr key={r.id}>
              <Td>
                {r.fname} {r.lname}
              </Td>
              <Td>{r.phone_number}</Td>
              <Td>{formatDateTime(r.requested_at)}</Td>
              <Td>
                <div className="flex flex-wrap justify-end gap-2">
                  {status === "pending" ? (
                    <>
                      <Button disabled={busy === r.id} onClick={() => act(r, "approve", "approved")}>
                        Approve
                      </Button>
                      <Button variant="danger" disabled={busy === r.id} onClick={() => act(r, "deny", "denied")}>
                        Deny
                      </Button>
                    </>
                  ) : (
                    <Button variant="secondary" disabled={busy === r.id} onClick={() => act(r, "clear-denial", "may ask again")}>
                      Clear denial
                    </Button>
                  )}
                </div>
              </Td>
            </tr>
          ))}
        </tbody>
      </Table>
      <Pager offset={offset} total={data.total} onChange={setOffset} />
    </>
  );
}

export function MembersScreen() {
  return (
    <div className="space-y-6">
      <h1 className="text-2xl md:text-3xl">Members</h1>
      <p className="text-sm text-muted">
        People join by messaging the household WhatsApp number. Approving lets them use the shared cart; clearing a denial lets
        that number ask again.
      </p>
      <section className="space-y-3">
        <h2 className="text-lg font-semibold">Waiting for approval</h2>
        <RequestTable status="pending" />
      </section>
      <section className="space-y-3">
        <h2 className="text-lg font-semibold">Denied</h2>
        <RequestTable status="denied" />
      </section>
    </div>
  );
}

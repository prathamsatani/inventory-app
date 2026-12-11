"use client";
import Link from "next/link";
import { useState } from "react";
import { qs, useApi } from "@/lib/api/client";
import type { Page, Role, UserAdmin } from "@/lib/api/types";
import { STATUS_LABEL } from "@/components/superadmin/UserDetailScreen";
import { Button, EmptyState, ErrorState, Input, Select, Table, Td, Th } from "@/components/ui";
import { Loading, PAGE_SIZE, Pager } from "@/components/admin/Pager";

export function UsersList() {
  const [draft, setDraft] = useState({ q: "", role_id: "", status: "" });
  const [applied, setApplied] = useState(draft);
  const [offset, setOffset] = useState(0);
  const roles = useApi<Role[]>("/roles", { shouldRetryOnError: false }); // needs rbac:manage; filter hidden otherwise
  const { data, error, isLoading, mutate } = useApi<Page<UserAdmin>>(`/users${qs({ ...applied, limit: PAGE_SIZE, offset })}`);
  return (
    <div className="space-y-4">
      <h1 className="text-2xl md:text-3xl">Users</h1>
      <form
        className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 lg:items-end"
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          setApplied(draft);
          setOffset(0);
        }}
      >
        <Input label="Search name, email or phone" value={draft.q} onChange={(e) => setDraft({ ...draft, q: e.target.value })} />
        {roles.data && (
          <Select label="Role" value={draft.role_id} onChange={(e) => setDraft({ ...draft, role_id: e.target.value })}>
            <option value="">All roles</option>
            {roles.data.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}
              </option>
            ))}
          </Select>
        )}
        <Select label="Account" value={draft.status} onChange={(e) => setDraft({ ...draft, status: e.target.value })}>
          <option value="">All accounts</option>
          {Object.entries(STATUS_LABEL).map(([v, label]) => (
            <option key={v} value={v}>
              {label}
            </option>
          ))}
        </Select>
        <Button type="submit">Apply filters</Button>
      </form>
      {isLoading ? (
        <Loading />
      ) : error ? (
        <ErrorState error={error} onRetry={() => mutate()} />
      ) : !data?.items.length ? (
        <EmptyState title="No users match" />
      ) : (
        <>
          <Table stack caption="Users">
            <thead>
              <tr>
                <Th>Name</Th>
                <Th>WhatsApp / email</Th>
                <Th>Role</Th>
                <Th>Status</Th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((u) => (
                <tr key={u.id}>
                  <Td>
                    <Link href={`/superadmin/users/${u.id}`} className="underline">
                      {u.fname} {u.lname}
                    </Link>
                  </Td>
                  <Td>{[u.phone_number, u.email].filter(Boolean).join(" · ")}</Td>
                  <Td>{u.role.name}</Td>
                  <Td>{STATUS_LABEL[u.status]}</Td>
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

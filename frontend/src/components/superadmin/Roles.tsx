"use client";
import { useState } from "react";
import { api, useApi } from "@/lib/api/client";
import type { Permission, Role } from "@/lib/api/types";
import { useSubmit } from "@/lib/useSubmit";
import { Button, Dialog, EmptyState, ErrorState, FormError, Input, Select, Spinner, useToast } from "@/components/ui";

function RoleForm({ role, roles, permissions, onClose, onSaved }: { role: Role | null; roles: Role[]; permissions: Permission[]; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const [name, setName] = useState(role?.name ?? "");
  const [parent, setParent] = useState(role?.parent_id ? String(role.parent_id) : "");
  const [perms, setPerms] = useState(new Set(role?.permissions ?? []));
  const toggle = (p: string) =>
    setPerms((s) => {
      const n = new Set(s);
      if (n.has(p)) n.delete(p);
      else n.add(p);
      return n;
    });
  return (
    <form
      className="space-y-3"
      onSubmit={async (e) => {
        e.preventDefault();
        const body = { name: name.trim(), parent_id: parent ? Number(parent) : null, permissions: [...perms] };
        const ok = await run(() => (role ? api.patch(`/roles/${role.id}`, body) : api.post("/roles", body)));
        if (ok) {
          toast(role ? "Role saved" : "Role created");
          onSaved();
          onClose();
        }
      }}
    >
      <Input label="Name" required value={name} onChange={(e) => setName(e.target.value)} error={fields.name} />
      <Select label="Parent role" value={parent} onChange={(e) => setParent(e.target.value)} error={fields.parent_id} hint="Inherits all of the parent's permissions.">
        <option value="">None</option>
        {roles
          .filter((r) => r.id !== role?.id)
          .map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}
            </option>
          ))}
      </Select>
      <fieldset className="rounded-xl border border-border bg-surface shadow-card p-3">
        <legend className="px-1 text-sm font-medium">Permissions</legend>
        <div className="grid gap-1 sm:grid-cols-2">
          {permissions.map((p) => (
            <label key={p.id} className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={perms.has(p.name)} onChange={() => toggle(p.name)} />
              <code>{p.name}</code>
            </label>
          ))}
        </div>
        {fields.permissions && (
          <p role="alert" className="mt-1 text-xs text-danger">
            {fields.permissions}
          </p>
        )}
      </fieldset>
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={busy || !name.trim()}>
          {busy ? "Saving…" : "Save"}
        </Button>
      </div>
    </form>
  );
}

export function Roles() {
  const roles = useApi<Role[]>("/roles");
  const perms = useApi<Permission[]>("/permissions");
  const [editing, setEditing] = useState<Role | "new" | null>(null);
  if (roles.isLoading || perms.isLoading) return <Spinner />;
  if (roles.error) return <ErrorState error={roles.error} onRetry={() => roles.mutate()} />;
  if (perms.error) return <ErrorState error={perms.error} onRetry={() => perms.mutate()} />;
  const list = roles.data ?? [];
  const nameOf = (id: number | null) => list.find((r) => r.id === id)?.name ?? "—";
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-2xl md:text-3xl">Roles</h1>
        <Button onClick={() => setEditing("new")}>New role</Button>
      </div>
      {list.length === 0 ? (
        <EmptyState title="No roles" />
      ) : (
        <ul className="space-y-3">
          {list.map((r) => (
            <li key={r.id} className="space-y-2 rounded-xl border border-border bg-surface shadow-card p-3">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h2 className="font-semibold">{r.name}</h2>
                  <p className="text-sm text-muted">Parent: {nameOf(r.parent_id)}</p>
                </div>
                <Button variant="secondary" className="min-h-8 px-3 py-1" onClick={() => setEditing(r)} aria-label={`Edit role ${r.name}`}>
                  Edit
                </Button>
              </div>
              <p className="text-sm">
                <span className="font-medium">Own permissions: </span>
                {r.permissions.length ? r.permissions.join(", ") : "none"}
              </p>
              <p className="text-sm text-muted">
                <span className="font-medium">Effective: </span>
                {r.effective_permissions.length ? r.effective_permissions.join(", ") : "none"}
              </p>
            </li>
          ))}
        </ul>
      )}
      <Dialog open={!!editing} onClose={() => setEditing(null)} title={editing === "new" ? "New role" : "Edit role"} wide>
        {editing && (
          <RoleForm
            role={editing === "new" ? null : editing}
            roles={list}
            permissions={perms.data ?? []}
            onClose={() => setEditing(null)}
            onSaved={() => roles.mutate()}
          />
        )}
      </Dialog>
    </div>
  );
}

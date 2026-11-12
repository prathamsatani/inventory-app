"use client";
import Link from "next/link";
import { useState } from "react";
import { api, useApi } from "@/lib/api/client";
import type { Permission, Role, UserDetail } from "@/lib/api/types";
import { formatDate } from "@/lib/format";
import { useSession } from "@/lib/session";
import { useSubmit } from "@/lib/useSubmit";
import { Button, ConfirmDialog, ErrorState, FormError, Input, Select, Spinner, useToast } from "@/components/ui";

/** API errors (409 last_superadmin, 403 cannot_modify_self, ...) carry readable messages; show them verbatim. */
const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong");

function Details({ user, canEdit, onSaved }: { user: UserDetail; canEdit: boolean; onSaved: () => void }) {
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const [f, setF] = useState({
    fname: user.fname,
    lname: user.lname,
    email: user.email,
    contact_number: user.contact_number ?? "",
    region: user.region ?? "",
  });
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  return (
    <form
      className="space-y-3"
      onSubmit={async (e) => {
        e.preventDefault();
        const ok = await run(() =>
          api.patch(`/users/${user.id}`, {
            fname: f.fname.trim(),
            lname: f.lname.trim(),
            email: f.email.trim(),
            contact_number: f.contact_number.trim() || null,
            region: f.region.trim() || null,
          }),
        );
        if (ok) {
          toast("User saved");
          onSaved();
        }
      }}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <Input label="First name" required value={f.fname} onChange={set("fname")} error={fields.fname} disabled={!canEdit} />
        <Input label="Last name" required value={f.lname} onChange={set("lname")} error={fields.lname} disabled={!canEdit} />
        <Input label="Email" type="email" required value={f.email} onChange={set("email")} error={fields.email} disabled={!canEdit} />
        <Input label="Contact number" value={f.contact_number} onChange={set("contact_number")} error={fields.contact_number} disabled={!canEdit} />
        <Input label="Region" value={f.region} onChange={set("region")} error={fields.region} disabled={!canEdit} />
      </div>
      <FormError message={error} />
      {canEdit && (
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : "Save details"}
        </Button>
      )}
    </form>
  );
}

function RoleForm({ user, roles, disabled, onSaved }: { user: UserDetail; roles: Role[]; disabled: boolean; onSaved: () => void }) {
  const toast = useToast();
  const { busy, error, run } = useSubmit();
  const [roleId, setRoleId] = useState(String(user.role.id));
  return (
    <form
      className="flex flex-wrap items-end gap-2"
      onSubmit={async (e) => {
        e.preventDefault();
        const ok = await run(() => api.put(`/users/${user.id}/role`, { role_id: Number(roleId) }));
        if (ok) {
          toast("Role changed");
          onSaved();
        }
      }}
    >
      <div className="min-w-48">
        <Select label="Role" value={roleId} onChange={(e) => setRoleId(e.target.value)} disabled={disabled}>
          {roles.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}
            </option>
          ))}
        </Select>
      </div>
      <Button type="submit" disabled={disabled || busy || roleId === String(user.role.id)}>
        {busy ? "Saving…" : "Change role"}
      </Button>
      <div className="w-full">
        <FormError message={error} />
      </div>
    </form>
  );
}

function Overrides({ user, permissions, disabled, onSaved }: { user: UserDetail; permissions: Permission[]; disabled: boolean; onSaved: () => void }) {
  const toast = useToast();
  const [error, setError] = useState<string | null>(null);
  const [busyPerm, setBusyPerm] = useState<string | null>(null);
  const state = (p: string) => {
    const o = user.overrides.find((x) => x.permission === p);
    return o ? (o.allow ? "allow" : "deny") : "inherit";
  };
  async function change(p: string, v: string) {
    setBusyPerm(p);
    setError(null);
    try {
      if (v === "inherit") await api.del(`/users/${user.id}/overrides/${p}`);
      else await api.put(`/users/${user.id}/overrides/${p}`, { allow: v === "allow" });
      toast(`${p}: ${v}`);
      onSaved();
    } catch (e) {
      setError(msg(e));
    } finally {
      setBusyPerm(null);
    }
  }
  return (
    <div className="space-y-2">
      <FormError message={error} />
      <ul className="divide-y divide-border rounded-lg border border-border">
        {permissions.map((p) => (
          <li key={p.id} className="flex flex-wrap items-center justify-between gap-2 p-2 text-sm">
            <span className="flex-1">
              <code>{p.name}</code>
              <span className="ml-2 text-muted">{user.permissions.includes(p.name) ? "effective: yes" : "effective: no"}</span>
            </span>
            <label className="flex items-center gap-2">
              <span className="sr-only">Override for {p.name}</span>
              <select
                value={state(p.name)}
                disabled={disabled || busyPerm === p.name}
                onChange={(e) => change(p.name, e.target.value)}
                className="rounded-md border border-border bg-background px-2 py-1"
              >
                <option value="inherit">Inherit from role</option>
                <option value="allow">Allow</option>
                <option value="deny">Deny</option>
              </select>
            </label>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function UserDetailScreen({ id }: { id: string }) {
  const { me, can } = useSession();
  const toast = useToast();
  const user = useApi<UserDetail>(`/users/${id}`);
  const roles = useApi<Role[]>(can("rbac:manage") ? "/roles" : null);
  const perms = useApi<Permission[]>(can("rbac:manage") ? "/permissions" : null);
  const [confirm, setConfirm] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  if (user.isLoading) return <Spinner />;
  if (user.error) return <ErrorState error={user.error} onRetry={() => user.mutate()} />;
  if (!user.data) return null;
  const u = user.data;
  const self = u.id === me.id;
  const refresh = () => user.mutate();
  async function reactivate() {
    setActionError(null);
    try {
      await api.post(`/users/${u.id}/reactivate`);
      toast("User reactivated");
      await refresh();
    } catch (e) {
      setActionError(msg(e));
    }
  }
  return (
    <div className="space-y-6">
      <Link href="/superadmin/users" className="text-sm underline">
        ← Users
      </Link>
      <div>
        <h1 className="text-2xl font-bold">
          {u.fname} {u.lname}
        </h1>
        <p className="text-sm text-muted">
          {u.email} · {u.role.name} · {u.is_active ? "Active" : "Inactive"} · joined {formatDate(u.created_at)}
        </p>
        {self && (
          <p role="note" className="mt-2 rounded-md bg-warning-bg px-3 py-2 text-sm text-warning-fg">
            This is your own account. You cannot change your role, permissions or active state.
          </p>
        )}
      </div>

      <section aria-labelledby="det-h" className="space-y-3">
        <h2 id="det-h" className="text-lg font-semibold">
          Details
        </h2>
        <Details key={u.id + u.email + u.fname + u.lname} user={u} canEdit={can("user:manage")} onSaved={refresh} />
      </section>

      {can("rbac:manage") && (
        <>
          <section aria-labelledby="role-h" className="space-y-3">
            <h2 id="role-h" className="text-lg font-semibold">
              Role
            </h2>
            {roles.isLoading ? (
              <Spinner />
            ) : roles.error ? (
              <ErrorState error={roles.error} onRetry={() => roles.mutate()} />
            ) : (
              roles.data && <RoleForm key={u.role.id} user={u} roles={roles.data} disabled={self} onSaved={refresh} />
            )}
          </section>
          <section aria-labelledby="ovr-h" className="space-y-3">
            <h2 id="ovr-h" className="text-lg font-semibold">
              Permission overrides
            </h2>
            {perms.isLoading ? (
              <Spinner />
            ) : perms.error ? (
              <ErrorState error={perms.error} onRetry={() => perms.mutate()} />
            ) : (
              perms.data && <Overrides user={u} permissions={perms.data} disabled={self} onSaved={refresh} />
            )}
          </section>
        </>
      )}

      {can("user:manage") && (
        <section aria-labelledby="act-h" className="space-y-3">
          <h2 id="act-h" className="text-lg font-semibold">
            Account status
          </h2>
          <FormError message={actionError} />
          {u.is_active ? (
            <Button variant="danger" disabled={self} onClick={() => setConfirm(true)}>
              Deactivate user
            </Button>
          ) : (
            <Button disabled={self} onClick={reactivate}>
              Reactivate user
            </Button>
          )}
        </section>
      )}

      <ConfirmDialog
        open={confirm}
        title="Deactivate user"
        message={`Deactivate ${u.fname} ${u.lname}? They will be signed out and unable to log in.`}
        confirmLabel="Deactivate"
        onClose={() => setConfirm(false)}
        onConfirm={async () => {
          await api.post(`/users/${u.id}/deactivate`); // errors (e.g. last_superadmin) show in the dialog
          toast("User deactivated");
          await refresh();
        }}
      />
    </div>
  );
}

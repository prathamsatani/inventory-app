"use client";
import Link from "next/link";
import { useState } from "react";
import { api, useApi } from "@/lib/api/client";
import type { AccountStatus, Permission, Role, UserDetail } from "@/lib/api/types";
import { formatDate } from "@/lib/format";
import { useSession } from "@/lib/session";
import { useSubmit } from "@/lib/useSubmit";
import { Button, ConfirmDialog, ErrorState, FormError, Input, Select, Spinner, useToast } from "@/components/ui";

/** API errors (409 last_superadmin, 403 cannot_modify_self, ...) carry readable messages; show them verbatim. */
const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong");

export const STATUS_LABEL: Record<AccountStatus, string> = {
  pending: "Waiting for approval",
  active: "Active",
  denied: "Denied",
  deactivated: "Deactivated",
};

function Details({ user, canEdit, onSaved }: { user: UserDetail; canEdit: boolean; onSaved: () => void }) {
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const [f, setF] = useState({
    fname: user.fname,
    lname: user.lname,
    email: user.email ?? "",
    phone_number: user.phone_number ?? "",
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
            // A WhatsApp-only member has no email; leave it unset until one is typed.
            ...(f.email.trim() ? { email: f.email.trim() } : {}),
            ...(f.phone_number.trim() ? { phone_number: f.phone_number.trim() } : {}),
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
        <Input label="Email" type="email" value={f.email} onChange={set("email")} error={fields.email} disabled={!canEdit} hint="Console sign-in only." />
        <Input label="WhatsApp number" type="tel" value={f.phone_number} onChange={set("phone_number")} error={fields.phone_number} disabled={!canEdit} hint="With country code, e.g. +1 617 555 0100." />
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
      <ul className="divide-y divide-border rounded-xl border border-border bg-surface shadow-card">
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
                className="rounded-md border border-border bg-surface px-2 py-1"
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
        <h1 className="text-2xl md:text-3xl">
          {u.fname} {u.lname}
        </h1>
        <p className="text-sm text-muted">
          {[u.phone_number, u.email].filter(Boolean).join(" · ")} · {u.role.name} · {STATUS_LABEL[u.status]} · joined {formatDate(u.created_at)}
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
        <Details key={[u.id, u.email, u.phone_number, u.fname, u.lname].join("|")} user={u} canEdit={can("user:manage")} onSaved={refresh} />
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
          {u.status === "active" ? (
            <Button variant="danger" disabled={self} onClick={() => setConfirm(true)}>
              Deactivate user
            </Button>
          ) : u.status === "deactivated" ? (
            <Button disabled={self} onClick={reactivate}>
              Reactivate user
            </Button>
          ) : (
            <p className="text-sm">
              {STATUS_LABEL[u.status]}.{" "}
              <Link href="/admin/members" className="underline">
                Decide on the Members page
              </Link>
            </p>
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

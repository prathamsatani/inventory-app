"use client";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api/client";
import { useSession } from "@/lib/session";
import { useSubmit } from "@/lib/useSubmit";
import { Button, FormError, Input, useToast } from "@/components/ui";

function DetailsForm() {
  const { me, can } = useSession();
  const router = useRouter();
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  return (
    <form
      className="space-y-4"
      onSubmit={async (e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        const s = (k: string) => String(f.get(k) ?? "").trim();
        const body: Record<string, unknown> = { fname: s("fname"), lname: s("lname"), contact_number: s("contact_number") || null, region: s("region") || null };
        if (can("cart:create")) body.cart_label = s("cart_label") || null;
        if (await run(() => api.patch("/users/me", body))) {
          toast("Profile saved");
          router.refresh();
        }
      }}
    >
      <h2 className="text-lg font-semibold">Your details</h2>
      <FormError message={error} />
      <p className="text-sm text-muted">
        {me.email} · {me.role.name}
      </p>
      <div className="grid gap-4 sm:grid-cols-2">
        <Input label="First name" name="fname" defaultValue={me.fname} required error={fields.fname} />
        <Input label="Last name" name="lname" defaultValue={me.lname} required error={fields.lname} />
        <Input label="Contact number" name="contact_number" type="tel" defaultValue={me.contact_number ?? ""} error={fields.contact_number} />
        <Input label="Region" name="region" defaultValue={me.region ?? ""} error={fields.region} />
        {can("cart:create") && (
          <Input label="Cart label" name="cart_label" maxLength={40} defaultValue={me.cart_label ?? ""} hint="Names your cart, e.g. “Groceries”." error={fields.cart_label} />
        )}
      </div>
      <Button type="submit" disabled={busy}>
        {busy ? "Saving…" : "Save"}
      </Button>
    </form>
  );
}

function PasswordForm() {
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  return (
    <form
      className="space-y-4"
      onSubmit={async (e) => {
        e.preventDefault();
        const form = e.currentTarget;
        const f = new FormData(form);
        const body = { current_password: f.get("current_password"), new_password: f.get("new_password") };
        if (await run(() => api.post("/users/me/password", body))) {
          toast("Password changed");
          form.reset();
        }
      }}
    >
      <h2 className="text-lg font-semibold">Change password</h2>
      <FormError message={error} />
      <Input label="Current password" name="current_password" type="password" autoComplete="current-password" required error={fields.current_password} />
      <Input
        label="New password"
        name="new_password"
        type="password"
        autoComplete="new-password"
        minLength={10}
        maxLength={128}
        required
        hint="10–128 characters. Other devices will be signed out."
        error={fields.new_password}
      />
      <Button type="submit" disabled={busy}>
        {busy ? "Changing…" : "Change password"}
      </Button>
    </form>
  );
}

export default function ProfilePage() {
  return (
    <div className="max-w-xl space-y-8">
      <h1 className="text-2xl md:text-3xl">Profile</h1>
      <DetailsForm />
      <PasswordForm />
    </div>
  );
}

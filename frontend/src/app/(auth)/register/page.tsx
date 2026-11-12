"use client";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { api } from "@/lib/api/client";
import { safeNext } from "@/lib/nextParam";
import { useSubmit } from "@/lib/useSubmit";
import { Button, FormError, Input } from "@/components/ui";

function RegisterForm() {
  const router = useRouter();
  const next = safeNext(useSearchParams().get("next"));
  const { busy, error, fields, run } = useSubmit();
  return (
    <form
      className="space-y-4"
      onSubmit={async (e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        const body = Object.fromEntries(
          ["email", "password", "fname", "lname", "contact_number", "region"]
            .map((k) => [k, String(f.get(k) ?? "").trim()])
            .filter(([k, v]) => v !== "" || k === "email" || k === "password"),
        );
        if (await run(() => api.post("/auth/register", body))) {
          router.replace(next);
          router.refresh();
        }
      }}
    >
      <h2 className="text-lg font-semibold">Create account</h2>
      <FormError message={error} />
      <div className="grid gap-4 sm:grid-cols-2">
        <Input label="First name" name="fname" autoComplete="given-name" required error={fields.fname} />
        <Input label="Last name" name="lname" autoComplete="family-name" required error={fields.lname} />
      </div>
      <Input label="Email" name="email" type="email" autoComplete="email" required error={fields.email} />
      <Input
        label="Password"
        name="password"
        type="password"
        autoComplete="new-password"
        minLength={10}
        maxLength={128}
        required
        hint="10–128 characters, and not the same as your email."
        error={fields.password}
      />
      <Input label="Contact number (optional)" name="contact_number" type="tel" autoComplete="tel" error={fields.contact_number} />
      <Input label="Region (optional)" name="region" error={fields.region} />
      <Button type="submit" disabled={busy} className="w-full">
        {busy ? "Creating…" : "Create account"}
      </Button>
      <p className="text-sm">
        Already registered? <Link href="/login" className="underline">Sign in</Link>
      </p>
    </form>
  );
}

export default function RegisterPage() {
  return (
    <Suspense>
      <RegisterForm />
    </Suspense>
  );
}

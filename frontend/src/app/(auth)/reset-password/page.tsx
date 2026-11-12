"use client";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { api } from "@/lib/api/client";
import { useSubmit } from "@/lib/useSubmit";
import { Button, EmptyState, FormError, Input } from "@/components/ui";

function ResetForm() {
  const router = useRouter();
  const token = useSearchParams().get("token");
  const { busy, error, fields, run } = useSubmit();
  if (!token)
    return (
      <EmptyState title="Missing reset token">
        <Link href="/forgot-password" className="underline">Request a new link</Link>
      </EmptyState>
    );
  return (
    <form
      className="space-y-4"
      onSubmit={async (e) => {
        e.preventDefault();
        const password = new FormData(e.currentTarget).get("password");
        if (await run(() => api.post("/auth/password-reset/confirm", { token, password }))) router.replace("/login");
      }}
    >
      <h2 className="text-lg font-semibold">Choose a new password</h2>
      <FormError message={error} />
      <Input
        label="New password"
        name="password"
        type="password"
        autoComplete="new-password"
        minLength={10}
        maxLength={128}
        required
        hint="10–128 characters."
        error={fields.password ?? fields.token}
      />
      <Button type="submit" disabled={busy} className="w-full">
        {busy ? "Saving…" : "Set password"}
      </Button>
    </form>
  );
}

export default function ResetPasswordPage() {
  return (
    <Suspense>
      <ResetForm />
    </Suspense>
  );
}

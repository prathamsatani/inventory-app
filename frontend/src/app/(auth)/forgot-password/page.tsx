"use client";
import Link from "next/link";
import { useState } from "react";
import { api } from "@/lib/api/client";
import { useSubmit } from "@/lib/useSubmit";
import { Button, FormError, Input } from "@/components/ui";

export default function ForgotPasswordPage() {
  const { busy, error, fields, run } = useSubmit();
  const [sent, setSent] = useState(false);
  if (sent)
    return (
      <div className="space-y-4" role="status">
        <p>If that email is registered, a reset link has been sent.</p>
        <Link href="/login" className="underline text-sm">Back to sign in</Link>
      </div>
    );
  return (
    <form
      className="space-y-4"
      onSubmit={async (e) => {
        e.preventDefault();
        const email = new FormData(e.currentTarget).get("email");
        if (await run(() => api.post("/auth/password-reset/request", { email }))) setSent(true);
      }}
    >
      <h2 className="text-lg font-semibold">Reset your password</h2>
      <FormError message={error} />
      <Input label="Email" name="email" type="email" autoComplete="email" required error={fields.email} />
      <Button type="submit" disabled={busy} className="w-full">
        {busy ? "Sending…" : "Send reset link"}
      </Button>
      <Link href="/login" className="underline text-sm">Back to sign in</Link>
    </form>
  );
}

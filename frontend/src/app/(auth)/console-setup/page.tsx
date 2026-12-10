"use client";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { api } from "@/lib/api/client";
import { useSubmit } from "@/lib/useSubmit";
import { Button, EmptyState, FormError, Input } from "@/components/ui";

// Reached from the one-time link the bot sends an Admin ("send me a console link").
function SetupForm() {
  const router = useRouter();
  const token = useSearchParams().get("token");
  const { busy, error, fields, run } = useSubmit();
  if (!token)
    return <EmptyState title="Missing link">Ask the WhatsApp bot for a new console link.</EmptyState>;
  return (
    <form
      className="space-y-4"
      onSubmit={async (e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        const body = { token, email: f.get("email"), password: f.get("password") };
        if (await run(() => api.post("/auth/console-setup/confirm", body))) {
          router.replace("/");
          router.refresh();
        }
      }}
    >
      <h2 className="text-lg font-semibold">Set up console sign-in</h2>
      <p className="text-sm text-muted">Choose the email and password you will use to sign in here.</p>
      <FormError message={error ?? fields.token ?? null} />
      <Input label="Email" name="email" type="email" autoComplete="email" required error={fields.email} />
      <Input
        label="Password"
        name="password"
        type="password"
        autoComplete="new-password"
        minLength={10}
        maxLength={128}
        required
        hint="10–128 characters."
        error={fields.password}
      />
      <Button type="submit" disabled={busy} className="w-full">
        {busy ? "Saving…" : "Save and sign in"}
      </Button>
    </form>
  );
}

export default function ConsoleSetupPage() {
  return (
    <Suspense>
      <SetupForm />
    </Suspense>
  );
}

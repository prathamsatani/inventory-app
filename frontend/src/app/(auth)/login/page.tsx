"use client";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { api } from "@/lib/api/client";
import { safeNext } from "@/lib/nextParam";
import { useSubmit } from "@/lib/useSubmit";
import { Button, FormError, Input } from "@/components/ui";

function LoginForm() {
  const router = useRouter();
  const next = safeNext(useSearchParams().get("next"));
  const { busy, error, fields, run } = useSubmit();
  return (
    <form
      className="space-y-4"
      onSubmit={async (e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        const ok = await run(() => api.post("/auth/login", { email: f.get("email"), password: f.get("password") }));
        if (ok) {
          router.replace(next);
          router.refresh();
        }
      }}
    >
      <h2 className="text-lg font-semibold">Sign in</h2>
      <FormError message={error} />
      <Input label="Email" name="email" type="email" autoComplete="email" required error={fields.email} />
      <Input label="Password" name="password" type="password" autoComplete="current-password" required error={fields.password} />
      <Button type="submit" disabled={busy} className="w-full">
        {busy ? "Signing in…" : "Sign in"}
      </Button>
      <p className="flex justify-between text-sm">
        <Link href="/forgot-password" className="underline">Forgot password?</Link>
        <Link href={`/register?next=${encodeURIComponent(next)}`} className="underline">Create account</Link>
      </p>
    </form>
  );
}

export default function LoginPage() {
  return (
    <Suspense>
      <LoginForm />
    </Suspense>
  );
}

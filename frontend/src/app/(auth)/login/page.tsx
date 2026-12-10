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
  const { busy, error, fields, code, run } = useSubmit();
  if (code === "no_console_access") return <UseWhatsApp />;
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
      <p className="text-sm">
        <Link href="/forgot-password" className="underline">Forgot password?</Link>
      </p>
      <p className="text-sm text-muted">New here? Members join by sending a message to the household WhatsApp number.</p>
    </form>
  );
}

function UseWhatsApp() {
  return (
    <div className="space-y-3">
      <h2 className="text-lg font-semibold">Please use WhatsApp</h2>
      <p>The console is for Admins. To add things to the shared cart, message the household WhatsApp number.</p>
      <Button className="w-full" onClick={() => location.reload()}>
        Sign in as someone else
      </Button>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense>
      <LoginForm />
    </Suspense>
  );
}

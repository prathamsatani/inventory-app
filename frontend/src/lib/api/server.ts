import "server-only";
import { cache } from "react";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import type { Me } from "./types";

const ORIGIN = process.env.API_ORIGIN ?? "http://localhost:8000";

/** Server-side GET against the API, forwarding the incoming session cookie. Returns null on 401/network failure. */
export async function serverGet<T>(path: string): Promise<{ status: number; data: T | null }> {
  const cookie = (await cookies()).toString();
  try {
    // On AWS the API's Function URL only answers requests carrying ORIGIN_VERIFY.
    const verify = process.env.ORIGIN_VERIFY;
    const headers: Record<string, string> = verify ? { cookie, "X-Origin-Verify": verify } : { cookie };
    const res = await fetch(`${ORIGIN.replace(/\/$/, "")}/api/v1${path}`, { headers, cache: "no-store" });
    return { status: res.status, data: res.ok ? ((await res.json()) as T) : null };
  } catch {
    return { status: 0, data: null };
  }
}

/** The current user, deduped per request. Redirects to /login on 401 (next defaults to "/"). */
export const getMe = cache(async (): Promise<Me> => {
  const { status, data } = await serverGet<Me>("/users/me");
  if (!data) {
    if (status === 401 || status === 0 || status === 403) redirect("/login");
    throw new Error(`Could not load session (${status})`);
  }
  return data;
});

"use client";
import type { CartView } from "./types";
import useSWR, { type SWRConfiguration } from "swr";

const BASE = "/api/v1";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public fields: Record<string, string> | null = null,
  ) {
    super(message);
  }
}

function loginUrl() {
  return `/login?next=${encodeURIComponent(location.pathname + location.search)}`;
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    method,
    credentials: "same-origin",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (res.status === 204 || res.status === 304) return undefined as T;
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    /* non-JSON body */
  }
  if (!res.ok) {
    const e = (data as { error?: { code?: string; message?: string; fields?: Record<string, string> | null } } | null)?.error;
    // 401 on login/register/password endpoints is a normal form error, not an expired session.
    if (res.status === 401 && !path.startsWith("/auth/") && typeof window !== "undefined") {
      window.location.assign(loginUrl());
    }
    throw new ApiError(res.status, e?.code ?? "error", e?.message ?? `Request failed (${res.status})`, e?.fields ?? null);
  }
  return data as T;
}

/** Same-origin JSON client. Paths are relative to /api/v1. 204/304 resolve to undefined. */
export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  post: <T = void>(path: string, body?: unknown) => request<T>("POST", path, body ?? {}),
  patch: <T>(path: string, body: unknown) => request<T>("PATCH", path, body),
  put: <T>(path: string, body: unknown) => request<T>("PUT", path, body),
  del: (path: string) => request<void>("DELETE", path),
};

/** SWR hook. Pass a null key to skip fetching. */
export function useApi<T>(key: string | null, config?: SWRConfiguration<T, ApiError>) {
  return useSWR<T, ApiError>(key, (k: string) => api.get<T>(k), config);
}

/**
 * The open cart, polled. "No open cart" (404) resolves to null instead of an error:
 * SWR pauses interval polling while a key is in error, so an error here would stop
 * viewers from ever seeing a newly created cart (FR-CART-9).
 */
export function useCurrentCart(config?: SWRConfiguration<CartView | null, ApiError>) {
  return useSWR<CartView | null, ApiError>(
    "/carts/current",
    (k: string) =>
      api.get<CartView>(k).catch((e) => {
        if (e instanceof ApiError && e.status === 404) return null;
        throw e;
      }),
    { refreshInterval: 5000, shouldRetryOnError: false, ...config },
  );
}

/** Build a query string from defined, non-empty values. */
export function qs(params: Record<string, string | number | boolean | null | undefined>) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}

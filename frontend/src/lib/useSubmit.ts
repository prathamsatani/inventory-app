"use client";
import { useState } from "react";
import { ApiError } from "@/lib/api/client";

/** Form submit state: `run(fn)` sets busy, captures ApiError into `error`, `fields` and `code`. Returns true on success. */
export function useSubmit() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fields, setFields] = useState<Record<string, string>>({});
  const [code, setCode] = useState<string | null>(null);
  async function run(fn: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    setFields({});
    setCode(null);
    try {
      await fn();
      return true;
    } catch (e) {
      if (e instanceof ApiError) {
        setFields(e.fields ?? {});
        setCode(e.code);
        // Field errors are shown inline; show the banner only when there are none.
        setError(e.fields ? null : e.message);
      } else setError("Network error. Please try again.");
      return false;
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, fields, code, run };
}

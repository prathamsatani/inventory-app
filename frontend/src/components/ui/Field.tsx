"use client";
import { useId, type InputHTMLAttributes, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";
import { ApiError } from "@/lib/api/client";

/** Pull `fields` out of an unknown caught error (empty object if not an ApiError). */
export function fieldErrors(e: unknown): Record<string, string> {
  return e instanceof ApiError && e.fields ? e.fields : {};
}

type Common = { label: string; error?: string; hint?: string };
const control =
  "block w-full rounded-md border border-border bg-background px-3 py-2 text-sm aria-[invalid=true]:border-danger";

function Wrap({ id, label, error, hint, children }: Common & { id: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="block text-sm font-medium">
        {label}
      </label>
      {children}
      {hint && !error && (
        <p id={`${id}-hint`} className="text-xs text-muted">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-err`} role="alert" className="text-xs text-danger">
          {error}
        </p>
      )}
    </div>
  );
}

function aria(id: string, error?: string, hint?: string) {
  return { "aria-invalid": !!error, "aria-describedby": error ? `${id}-err` : hint ? `${id}-hint` : undefined } as const;
}

/** Labelled input. `error` is typically `errors[name]` from fieldErrors(e). */
export function Input({ label, error, hint, className = "", ...p }: Common & InputHTMLAttributes<HTMLInputElement>) {
  const id = useId();
  return (
    <Wrap id={id} label={label} error={error} hint={hint}>
      <input id={id} className={`${control} ${className}`} {...aria(id, error, hint)} {...p} />
    </Wrap>
  );
}

export function Select({ label, error, hint, className = "", ...p }: Common & SelectHTMLAttributes<HTMLSelectElement>) {
  const id = useId();
  return (
    <Wrap id={id} label={label} error={error} hint={hint}>
      <select id={id} className={`${control} ${className}`} {...aria(id, error, hint)} {...p} />
    </Wrap>
  );
}

export function Textarea({ label, error, hint, className = "", ...p }: Common & TextareaHTMLAttributes<HTMLTextAreaElement>) {
  const id = useId();
  return (
    <Wrap id={id} label={label} error={error} hint={hint}>
      <textarea id={id} rows={3} className={`${control} ${className}`} {...aria(id, error, hint)} {...p} />
    </Wrap>
  );
}

/** Form-level error banner (non-field errors). */
export function FormError({ message }: { message?: string | null }) {
  return message ? (
    <p role="alert" className="rounded-md border border-danger px-3 py-2 text-sm text-danger">
      {message}
    </p>
  ) : null;
}

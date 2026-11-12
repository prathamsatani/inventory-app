"use client";
import { useEffect, useRef } from "react";

/** Native <dialog> modal. Controlled via `open`; Esc / backdrop click call onClose. */
export function Dialog({
  open,
  onClose,
  title,
  children,
  wide,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  children: React.ReactNode;
  wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog
      ref={ref}
      aria-labelledby="dlg-title"
      onClose={onClose}
      onClick={(e) => e.target === ref.current && onClose()}
      className={`m-auto w-[calc(100%-1rem)] ${wide ? "max-w-2xl" : "max-w-md"} rounded-lg border border-border bg-background p-0 text-foreground`}
    >
      {open && (
        <div className="max-h-[90vh] overflow-y-auto p-4 sm:p-6">
          <div className="mb-4 flex items-start justify-between gap-4">
            <h2 id="dlg-title" className="text-lg font-semibold">
              {title}
            </h2>
            <button type="button" onClick={onClose} aria-label="Close" className="rounded p-1 text-xl leading-none">
              ×
            </button>
          </div>
          {children}
        </div>
      )}
    </dialog>
  );
}

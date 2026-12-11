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
      className={`sheet mx-0 mt-auto mb-0 w-full max-w-none rounded-t-2xl border border-border bg-surface p-0 text-foreground shadow-pop sm:m-auto sm:w-[calc(100%-2rem)] sm:rounded-2xl ${wide ? "sm:max-w-2xl" : "sm:max-w-md"}`}
    >
      {open && (
        <div className="max-h-[88dvh] overflow-y-auto p-5 pb-[max(1.25rem,env(safe-area-inset-bottom))] sm:p-6">
          <div aria-hidden className="mx-auto -mt-2 mb-3 h-1 w-10 rounded-full bg-border sm:hidden" />
          <div className="mb-4 flex items-start justify-between gap-4">
            <h2 id="dlg-title" className="font-serif text-xl font-medium">
              {title}
            </h2>
            <button type="button" onClick={onClose} aria-label="Close" className="-mr-2 -mt-1 grid size-9 place-items-center rounded-full text-xl leading-none text-muted hover:bg-surface-2 hover:text-foreground">
              ×
            </button>
          </div>
          {children}
        </div>
      )}
    </dialog>
  );
}

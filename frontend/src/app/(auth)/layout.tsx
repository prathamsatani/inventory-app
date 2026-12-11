export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <main className="mx-auto flex w-full max-w-md flex-1 flex-col justify-center px-4 py-10">
      <div className="mb-8 flex flex-col items-center gap-3 text-center">
        <span aria-hidden className="grid size-12 place-items-center rounded-2xl bg-primary text-primary-fg shadow-pop">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" className="size-6">
            <path d="M3 4h2l2.4 10.2a1.5 1.5 0 0 0 1.5 1.1h7.7a1.5 1.5 0 0 0 1.5-1.1L20 7H6.2M9.5 20h.01M17 20h.01" />
          </svg>
        </span>
        <h1 className="text-3xl">Shared Cart</h1>
        <p className="text-sm text-muted">Ordering together, one cart at a time.</p>
      </div>
      <div className="rounded-2xl border border-border bg-surface p-6 shadow-pop sm:p-8">{children}</div>
    </main>
  );
}

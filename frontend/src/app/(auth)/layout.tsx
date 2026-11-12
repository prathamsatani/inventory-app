export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <main className="mx-auto flex w-full max-w-md flex-1 flex-col justify-center p-4">
      <h1 className="mb-4 text-center text-2xl font-bold">Shared Cart</h1>
      <div className="rounded-lg border border-border bg-surface p-6">{children}</div>
    </main>
  );
}

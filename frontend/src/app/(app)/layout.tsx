import { getMe } from "@/lib/api/server";
import { SessionProvider } from "@/lib/session";
import { ToastProvider } from "@/components/ui";
import { AppHeader } from "@/components/AppHeader";

export default async function AppLayout({ children }: LayoutProps<"/">) {
  const me = await getMe(); // redirects to /login on 401
  return (
    <SessionProvider me={me}>
      <ToastProvider>
        <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:bg-background focus:p-2">
          Skip to content
        </a>
        <AppHeader />
        <main id="main" className="mx-auto w-full max-w-5xl flex-1 p-4">
          {children}
        </main>
      </ToastProvider>
    </SessionProvider>
  );
}

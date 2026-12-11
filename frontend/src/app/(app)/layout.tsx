import { getMe } from "@/lib/api/server";
import { SessionProvider } from "@/lib/session";
import { ToastProvider } from "@/components/ui";
import { AppHeader } from "@/components/AppHeader";

export default async function AppLayout({ children }: LayoutProps<"/">) {
  const me = await getMe(); // redirects to /login on 401
  return (
    <SessionProvider me={me}>
      <ToastProvider>
        <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:rounded-lg focus:bg-surface focus:p-2 focus:shadow-pop">
          Skip to content
        </a>
        <AppHeader />
        <div className="flex flex-1 flex-col lg:pl-64">
          <main id="main" className="mx-auto w-full max-w-6xl flex-1 px-4 pb-[calc(6rem+env(safe-area-inset-bottom))] pt-5 md:px-8 md:pt-8 lg:pb-12">
            {children}
          </main>
        </div>
      </ToastProvider>
    </SessionProvider>
  );
}

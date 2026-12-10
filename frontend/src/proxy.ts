import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

// Optimistic check only: the real session check is in (app)/layout.tsx.
export function proxy(request: NextRequest) {
  if (request.cookies.has("session")) return NextResponse.next();
  const { pathname, search } = request.nextUrl;
  const url = new URL("/login", request.url);
  url.searchParams.set("next", pathname + search);
  return NextResponse.redirect(url);
}

// App routes only: skip api, Next internals, static files and the (auth) pages.
export const config = {
  matcher: [
    "/((?!api|_next|login|console-setup|forgot-password|reset-password|favicon.ico|.*\\..*).*)",
  ],
};

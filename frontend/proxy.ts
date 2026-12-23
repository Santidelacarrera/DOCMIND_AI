import { NextResponse, type NextRequest } from "next/server";

import { contentSecurityPolicy, newNonce } from "./lib/csp";

// A new nonce per page request. Next.js reads it from the request's Content-Security-Policy header
// and applies it to the scripts it renders, so every page must render per request (app/layout.tsx).
export function proxy(request: NextRequest) {
  const policy = contentSecurityPolicy(
    newNonce(),
    process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000",
    process.env.NODE_ENV !== "production",
  );
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("Content-Security-Policy", policy);
  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set("Content-Security-Policy", policy);
  return response;
}

export const config = {
  matcher: [
    {
      // Static files and prefetches carry no scripts of their own to protect.
      source: "/((?!_next/static|_next/image|favicon.ico).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
};

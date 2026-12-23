// Content-Security-Policy for every page (proxy.ts). Scripts run only with this request's nonce:
// Next.js reads the nonce from the request's CSP header and puts it on its own scripts, and
// 'strict-dynamic' lets those load the page bundles. Styles keep 'unsafe-inline' because React
// writes style="" attributes, which a nonce cannot cover; a style cannot run code.

/** A fresh, unguessable nonce for one request (128 random bits, base64). */
export function newNonce(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return btoa(String.fromCharCode(...bytes));
}

/**
 * The origin of NEXT_PUBLIC_API_URL, the only form that may go into connect-src and frame-src: http or
 * https, a host, no user, path, query or fragment. Anything else (a typo, a quote or ";" that would add a
 * directive, a path that a CSP source would read differently) throws. next.config.mjs runs the same
 * check at build time, so a bad value stops the build instead of reaching a page.
 */
const LOOPBACK_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);

export function apiOrigin(raw: string): string {
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    throw new Error(`NEXT_PUBLIC_API_URL is not a URL: ${JSON.stringify(raw)}`);
  }
  if (
    (url.protocol !== "http:" && url.protocol !== "https:") ||
    url.username || url.password || url.search || url.hash ||
    (url.pathname !== "/" && url.pathname !== "") ||
    raw.trim() !== raw
  ) {
    throw new Error(`NEXT_PUBLIC_API_URL must be an http(s) origin with no path: ${JSON.stringify(raw)}`);
  }
  // The session cookie and the CSRF token go to this origin: plain http only to this machine.
  if (url.protocol === "http:" && !LOOPBACK_HOSTS.has(url.hostname)) {
    throw new Error(`NEXT_PUBLIC_API_URL must use https unless it is this machine: ${JSON.stringify(raw)}`);
  }
  return url.origin;
}

export function contentSecurityPolicy(nonce: string, apiUrl: string, isDev: boolean): string {
  if (!/^[A-Za-z0-9+/=]+$/.test(nonce)) throw new Error("invalid CSP nonce");
  const api = apiOrigin(apiUrl);
  return [
    "default-src 'self'",
    // 'unsafe-eval' only in development: React uses eval there to rebuild server error stacks.
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${isDev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "media-src 'self' blob:",
    `connect-src 'self' ${api}`,
    `frame-src ${api}`,
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

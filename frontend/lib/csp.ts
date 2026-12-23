// Content-Security-Policy for every page (proxy.ts). Scripts run only with this request's nonce:
// Next.js reads the nonce from the request's CSP header and puts it on its own scripts, and
// 'strict-dynamic' lets those load the page bundles. Styles keep 'unsafe-inline' because React
// writes style="" attributes, which a nonce cannot cover; a style cannot run code.

/** A fresh, unguessable nonce for one request (128 random bits, base64). */
export function newNonce(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return btoa(String.fromCharCode(...bytes));
}

export function contentSecurityPolicy(nonce: string, apiUrl: string, isDev: boolean): string {
  if (!/^[A-Za-z0-9+/=]+$/.test(nonce)) throw new Error("invalid CSP nonce");
  return [
    "default-src 'self'",
    // 'unsafe-eval' only in development: React uses eval there to rebuild server error stacks.
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${isDev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "media-src 'self' blob:",
    `connect-src 'self' ${apiUrl}`,
    `frame-src ${apiUrl}`,
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

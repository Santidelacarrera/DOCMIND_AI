const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

const CSRF_STORAGE_KEY = "docmind_csrf";

function csrfToken(): string | undefined {
  if (typeof document === "undefined") return undefined;
  const fromCookie = document.cookie
    .split("; ")
    .find((item) => item.startsWith("csrf_token="))
    ?.split("=")[1];
  if (fromCookie) return fromCookie;
  try {
    return window.sessionStorage.getItem(CSRF_STORAGE_KEY) ?? undefined;
  } catch {
    return undefined;
  }
}

function storeCsrf(token: unknown) {
  if (typeof window === "undefined" || typeof token !== "string" || !token) return;
  try {
    window.sessionStorage.setItem(CSRF_STORAGE_KEY, token);
  } catch {
    // sessionStorage can be disabled in strict privacy modes
  }
}

function clearCsrf() {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.removeItem(CSRF_STORAGE_KEY);
  } catch {
    // ignore
  }
}

export function csrfHeaders(): HeadersInit {
  const csrf = csrfToken();
  return csrf ? { "X-CSRF-Token": csrf } : {};
}

async function ensureCsrfToken(path: string, method: string) {
  if (csrfToken()) return;
  const isMutation = ["POST", "PUT", "PATCH", "DELETE"].includes(method.toUpperCase());
  const isBootstrap = path.startsWith("/api/v1/organizations");
  if (!isMutation && !isBootstrap) return;
  if (path.startsWith("/api/v1/auth/login") || path.startsWith("/api/v1/auth/register")) return;
  try {
    const me = await fetch(apiUrl("/api/v1/auth/me"), { credentials: "include" });
    if (me.ok) {
      const body = (await me.json()) as { csrf_token?: string };
      storeCsrf(body.csrf_token);
    }
  } catch {
    // ignore network failure; the main request will report it
  }
}

/**
 * The URL of an API path. Only a path on the API host is accepted: an absolute URL, a
 * protocol-relative "//host" or "@host" would send the session cookie and the CSRF token
 * to another server ("https://api" + "@evil.example/x" reads as user "api" at evil.example).
 */
export function apiUrl(path: string): string {
  const base = new URL(API_URL);
  if (!path.startsWith("/") || path.startsWith("//") || path.includes("\\")) {
    throw new Error(`API path must start with a single "/": ${path}`);
  }
  const url = new URL(`${API_URL}${path}`);
  if (url.origin !== base.origin) {
    throw new Error(`API path leaves the API host: ${path}`);
  }
  return url.toString();
}

/**
 * apiUrl() for a link drawn on the page (href). A path it refuses, or a malformed
 * NEXT_PUBLIC_API_URL, must not take the whole page down while it renders: the link points
 * nowhere (DEAD_LINK) and the reason goes to the console; pages leave such a link out rather than draw a
 * button that does nothing. Requests keep using apiUrl(), which throws.
 */
export const DEAD_LINK = "#";

export function apiHref(path: string): string {
  try {
    return apiUrl(path);
  } catch (error) {
    console.error(error);
    return DEAD_LINK;
  }
}

export async function api(path: string, init: RequestInit = {}) {
  const target = apiUrl(path); // before anything is fetched, the /auth/me bootstrap included
  const method = (init.method ?? "GET").toUpperCase();
  await ensureCsrfToken(path, method);
  const headers = new Headers(init.headers);
  const csrf = csrfHeaders();
  Object.entries(csrf).forEach(([k, v]) => {
    if (!headers.has(k)) headers.set(k, String(v));
  });
  if (!(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(target, {
    credentials: "include",
    ...init,
    headers,
  });
  if (response.ok) {
    if (path.startsWith("/api/v1/auth/logout")) {
      clearCsrf();
    } else if (
      path.startsWith("/api/v1/auth/login") ||
      path.startsWith("/api/v1/auth/register") ||
      path.startsWith("/api/v1/auth/me")
    ) {
      response
        .clone()
        .json()
        .then((body: { csrf_token?: string }) => storeCsrf(body?.csrf_token))
        .catch(() => {});
    }
  }
  return response;
}

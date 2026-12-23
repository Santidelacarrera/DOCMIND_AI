// The Content-Security-Policy is set per request in proxy.ts, with a fresh script nonce.

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(self), geolocation=()" },
  { key: "Strict-Transport-Security", value: "max-age=31536000; includeSubDomains" },
];

// NEXT_PUBLIC_API_URL is built into the pages and the Content-Security-Policy, so a bad value stops the
// build here. Same rule as apiOrigin() in lib/csp.ts (tests/unit/csp.test.ts checks that they agree).
/** @param {string} raw @returns {string | null} */
export function checkApiUrl(raw) {
  let url;
  try {
    url = new URL(raw);
  } catch {
    return `NEXT_PUBLIC_API_URL is not a URL: ${JSON.stringify(raw)}`;
  }
  const bad = (url.protocol !== "http:" && url.protocol !== "https:") || url.username || url.password ||
    url.search || url.hash || (url.pathname !== "/" && url.pathname !== "") || raw.trim() !== raw;
  if (bad) return `NEXT_PUBLIC_API_URL must be an http(s) origin with no path: ${JSON.stringify(raw)}`;
  const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  return url.protocol === "http:" && !loopback
    ? `NEXT_PUBLIC_API_URL must use https unless it is this machine: ${JSON.stringify(raw)}`
    : null;
}

const apiUrlProblem = checkApiUrl(process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000");
if (apiUrlProblem) throw new Error(apiUrlProblem);

/** @type {import('next').NextConfig} */
const nextConfig = {
  poweredByHeader: false,
  reactStrictMode: true,
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default nextConfig;

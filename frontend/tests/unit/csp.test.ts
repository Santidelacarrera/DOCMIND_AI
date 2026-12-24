// The page Content-Security-Policy (lib/csp.ts, sent by proxy.ts): scripts need this request's nonce.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { checkApiUrl } from "../../next.config.mjs";
import { apiOrigin, contentSecurityPolicy, newNonce } from "../../lib/csp.ts";

const directive = (policy: string, name: string) =>
  policy.split("; ").find((d) => d.startsWith(`${name} `)) ?? "";

describe("contentSecurityPolicy", () => {
  it("lets scripts run only with the request's nonce in production", () => {
    const policy = contentSecurityPolicy("abc123==", "https://api.example.cl", false);
    const scripts = directive(policy, "script-src");
    assert.equal(scripts, "script-src 'self' 'nonce-abc123==' 'strict-dynamic'");
    assert.ok(!scripts.includes("unsafe-inline") && !scripts.includes("unsafe-eval"));
  });

  it("adds 'unsafe-eval' only in development", () => {
    assert.ok(directive(contentSecurityPolicy("n0nce", "http://localhost:8000", true), "script-src").endsWith(" 'unsafe-eval'"));
  });

  it("keeps the API origin for fetches and frames and forbids framing the app", () => {
    const policy = contentSecurityPolicy("n0nce", "https://api.example.cl", false);
    assert.equal(directive(policy, "connect-src"), "connect-src 'self' https://api.example.cl");
    assert.equal(directive(policy, "frame-src"), "frame-src https://api.example.cl");
    assert.equal(directive(policy, "frame-ancestors"), "frame-ancestors 'none'");
    assert.equal(directive(policy, "object-src"), "object-src 'none'");
  });

  it("refuses a nonce that could break out of the directive", () => {
    assert.throws(() => contentSecurityPolicy("x' 'unsafe-inline", "https://api.example.cl", false));
  });
});

const GOOD = [
  "https://api.example.cl", "https://api.example.cl/", "http://localhost:8000", "http://127.0.0.1:8000",
  "http://[::1]:8000",
];
const BAD = [
  "api.example.cl",
  "https://api.example.cl/v1",
  "https://api.example.cl; script-src *",
  "https://api.example.cl 'unsafe-inline'",
  " https://api.example.cl",
  "https://user:pw@api.example.cl",
  "https://api.example.cl?x=1",
  "javascript:alert(1)",
  "ftp://api.example.cl",
  "http://api.example.cl",
  "http://10.0.0.5:8000",
  "http://localhost.example.cl",
  "http://[::2]:8000",
];

describe("apiOrigin", () => {
  it("keeps only the origin of a good API URL", () => {
    assert.deepEqual(GOOD.map(apiOrigin),
      ["https://api.example.cl", "https://api.example.cl", "http://localhost:8000", "http://127.0.0.1:8000",
        "http://[::1]:8000"]);
  });

  it("refuses anything that is not a bare http(s) origin, so it cannot add a CSP directive", () => {
    for (const raw of BAD) assert.throws(() => apiOrigin(raw), /NEXT_PUBLIC_API_URL/, raw);
    assert.throws(() => contentSecurityPolicy("n0nce", "https://api.example.cl; script-src *", false));
  });

  it("agrees with the build-time check in next.config.mjs", () => {
    for (const raw of GOOD) assert.equal(checkApiUrl(raw), null, raw);
    for (const raw of BAD) assert.match(String(checkApiUrl(raw)), /NEXT_PUBLIC_API_URL/, raw);
  });
});

describe("newNonce", () => {
  it("is base64 of 16 random bytes and different every time", () => {
    const a = newNonce();
    const b = newNonce();
    assert.match(a, /^[A-Za-z0-9+/]{22}==$/);
    assert.notEqual(a, b);
  });
});

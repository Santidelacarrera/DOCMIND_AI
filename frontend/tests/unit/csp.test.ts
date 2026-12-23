// The page Content-Security-Policy (lib/csp.ts, sent by proxy.ts): scripts need this request's nonce.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { contentSecurityPolicy, newNonce } from "../../lib/csp.ts";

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

describe("newNonce", () => {
  it("is base64 of 16 random bytes and different every time", () => {
    const a = newNonce();
    const b = newNonce();
    assert.match(a, /^[A-Za-z0-9+/]{22}==$/);
    assert.notEqual(a, b);
  });
});

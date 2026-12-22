// Unit tests for the API client: CSRF handling, headers and credentials. fetch, document and
// sessionStorage are replaced with in-memory fakes; nothing goes over the network.
import assert from "node:assert/strict";
import { beforeEach, describe, it } from "node:test";

type Call = { url: string; init: RequestInit & { headers?: Headers } };

const calls: Call[] = [];
let responses: Record<string, unknown> = {};
const storage = new Map<string, string>();
const page = { cookie: "" };

const g = globalThis as unknown as Record<string, unknown>;
g.document = page;
g.window = {
  sessionStorage: {
    getItem: (k: string) => storage.get(k) ?? null,
    setItem: (k: string, v: string) => void storage.set(k, v),
    removeItem: (k: string) => void storage.delete(k),
  },
};
g.fetch = async (url: string, init: RequestInit = {}) => {
  calls.push({ url, init: init as Call["init"] });
  const path = new URL(url).pathname;
  return new Response(JSON.stringify(responses[path] ?? {}), { status: path in responses ? 200 : 404 });
};
process.env.NEXT_PUBLIC_API_URL = "https://api.example.test";

const { api, csrfHeaders } = await import("../../lib/api.ts");

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

beforeEach(() => {
  calls.length = 0;
  responses = {};
  storage.clear();
  page.cookie = "";
});

describe("api()", () => {
  it("sends cookies and JSON to the configured API host", async () => {
    responses["/api/v1/documents"] = [];
    await api("/api/v1/documents");
    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, "https://api.example.test/api/v1/documents");
    assert.equal(calls[0].init.credentials, "include");
    assert.equal(calls[0].init.headers?.get("Content-Type"), "application/json");
  });

  it("leaves Content-Type to the browser for a file upload", async () => {
    page.cookie = "csrf_token=abc";
    await api("/api/v1/documents", { method: "POST", body: new FormData() });
    assert.equal(calls[0].init.headers?.has("Content-Type"), false);
  });

  it("gets a CSRF token from /auth/me before the first mutation and sends it", async () => {
    responses["/api/v1/auth/me"] = { csrf_token: "from-me" };
    responses["/api/v1/projects"] = {};
    await api("/api/v1/projects", { method: "POST", body: "{}" });
    assert.deepEqual(calls.map((c) => new URL(c.url).pathname), ["/api/v1/auth/me", "/api/v1/projects"]);
    assert.equal(calls[1].init.headers?.get("X-CSRF-Token"), "from-me");
  });

  it("does not ask /auth/me before logging in", async () => {
    responses["/api/v1/auth/login"] = { csrf_token: "after-login" };
    await api("/api/v1/auth/login", { method: "POST", body: "{}" });
    assert.equal(calls.length, 1);
    await flush();
    assert.deepEqual(csrfHeaders(), { "X-CSRF-Token": "after-login" }); // stored from the response
  });

  it("prefers the CSRF cookie over the stored token", async () => {
    storage.set("docmind_csrf", "stored");
    page.cookie = "theme=dark; csrf_token=from-cookie";
    assert.deepEqual(csrfHeaders(), { "X-CSRF-Token": "from-cookie" });
  });

  it("keeps a CSRF header the caller set", async () => {
    page.cookie = "csrf_token=from-cookie";
    await api("/api/v1/projects", { method: "PATCH", body: "{}", headers: { "X-CSRF-Token": "explicit" } });
    assert.equal(calls[0].init.headers?.get("X-CSRF-Token"), "explicit");
  });

  it("forgets the stored token on logout", async () => {
    storage.set("docmind_csrf", "stored");
    responses["/api/v1/auth/logout"] = {};
    await api("/api/v1/auth/logout", { method: "POST" });
    assert.deepEqual(csrfHeaders(), {});
  });

  it("sends no CSRF header when there is no token", () => {
    assert.deepEqual(csrfHeaders(), {});
  });
});

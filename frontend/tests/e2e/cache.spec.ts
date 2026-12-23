import { expect, test } from "./test";

const API = process.env.E2E_API_URL ?? "http://localhost:8000";
const PASSWORD = "correct-horse-battery-staple";

// A page carries its own script nonce and, after login, the user's data: no shared cache (a CDN or proxy in
// front of the frontend) may keep it. /login is checked in csp.spec.ts; this covers a signed-in page and the
// prefetch payload that proxy.ts leaves out of its matcher.
const shareable = (cacheControl: string) => /\bpublic\b|s-maxage/i.test(cacheControl);

test("signed-in pages and their prefetch payload are never cacheable by a shared cache", async ({ page, request }) => {
  const email = `cache-e2e-${Date.now()}@example.com`;
  const registered = await request.post(`${API}/api/v1/auth/register`, {
    data: { email, password: PASSWORD, organization_name: "Cache E2E" },
  });
  expect(registered.status()).toBe(201);

  await page.goto("/login");
  await page.getByLabel("Correo electrónico").fill(email);
  await page.getByLabel("Contraseña").fill(PASSWORD);
  await page.getByRole("button", { name: "Entrar al panel" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);

  const dashboard = await page.goto("/dashboard");
  const pageCache = dashboard?.headers()["cache-control"] ?? "";
  expect(pageCache).toContain("no-store");
  expect(shareable(pageCache)).toBe(false);

  // What the router fetches when it prefetches a link: the RSC payload, which proxy.ts does not see.
  const prefetch = await page.request.get("/dashboard", {
    headers: { rsc: "1", "next-router-prefetch": "1" },
  });
  expect(prefetch.ok()).toBe(true);
  const prefetchCache = prefetch.headers()["cache-control"] ?? "";
  expect(prefetchCache, "the prefetch payload must not be cacheable by a shared cache").toMatch(/private|no-store/);
  expect(shareable(prefetchCache)).toBe(false);
});

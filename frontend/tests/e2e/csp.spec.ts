import { expect, test } from "@playwright/test";

// Each page gets a script nonce of its own (proxy.ts), and the page still runs: nothing it needs is
// blocked by the Content-Security-Policy.
test("pages carry a fresh script nonce and run without CSP violations", async ({ page }) => {
  const violations: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error" && /Content Security Policy/i.test(msg.text())) violations.push(msg.text());
  });

  const first = await page.goto("/login");
  const policy = first?.headers()["content-security-policy"] ?? "";
  const nonce = /'nonce-([A-Za-z0-9+/=]+)'/.exec(policy)?.[1];
  expect(nonce, "script-src should name a nonce").toBeTruthy();
  const scriptSrc = policy.split("; ").find((d) => d.startsWith("script-src ")) ?? "";
  expect(scriptSrc).not.toContain("unsafe-inline");
  // A page with a nonce in it must never be kept by a shared cache.
  const cacheControl = first?.headers()["cache-control"] ?? "";
  expect(cacheControl).toContain("no-store");
  expect(cacheControl).not.toContain("public");

  // Next.js put the nonce on its scripts, and the page hydrated: only the client code shows this error.
  expect(await page.locator("script[nonce]").count()).toBeGreaterThan(0);
  await page.getByLabel("Correo electrónico").fill(`csp-${Date.now()}@example.com`);
  await page.getByLabel("Contraseña").fill("not-the-password-123");
  await page.getByRole("button", { name: "Entrar al panel" }).click();
  await expect(page.getByText("Correo o contraseña incorrectos.")).toBeVisible();

  const second = await page.goto("/login");
  expect(second?.headers()["content-security-policy"]).not.toContain(`'nonce-${nonce}'`);
  expect(violations).toEqual([]);
});

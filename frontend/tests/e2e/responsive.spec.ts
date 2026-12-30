import { expect, test } from "./test";

const API = process.env.E2E_API_URL ?? "http://localhost:8000";

// Phone width: every main page must fit without horizontal scrolling and keep its navigation usable.
test.use({ viewport: { width: 375, height: 812 } });

test("main pages fit a phone screen without horizontal scrolling", async ({ page, request }) => {
  const email = `mobile-e2e-${Date.now()}@example.com`;
  const password = "correct-horse-battery-staple";
  const registered = await request.post(`${API}/api/v1/auth/register`, {
    data: { email, password, organization_name: "Mobile E2E" },
  });
  expect(registered.status()).toBe(201);
  await page.goto("/login");
  await page.getByLabel("Correo electrónico").fill(email);
  await page.getByLabel("Contraseña").fill(password);
  await page.getByRole("button", { name: "Entrar al panel" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  for (const path of [
    "/dashboard",
    "/documents",
    "/assistant",
    "/review",
    "/projects",
    "/finance",
    "/tax",
    "/reports",
    "/alerts",
    "/calendar",
    "/intelligence",
    "/risks",
    "/legal",
    "/timeline",
    "/approvals",
    "/members",
    "/schemas",
    "/classification",
    "/billing",
    "/audit",
    "/webhooks",
    "/privacy",
    "/settings",
  ]) {
    await page.goto(path);
    await expect(page.getByRole("navigation", { name: "Navegación principal" })).toBeVisible();
    await page.waitForTimeout(1000);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow, `${path} overflows horizontally by ${overflow}px`).toBeLessThanOrEqual(1);
  }
});

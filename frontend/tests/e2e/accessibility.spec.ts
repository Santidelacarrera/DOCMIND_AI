import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const API = process.env.E2E_API_URL ?? "http://localhost:8000";
const PASSWORD = "correct-horse-battery-staple";

test("core routes pass axe-core WCAG 2.1 AA without serious/critical violations and /onboarding fits 375px", async ({
  page,
  request,
}) => {
  test.slow();
  const email = `a11y-e2e-${Date.now()}@example.com`;
  const regRes = await request.post(`${API}/api/v1/auth/register`, {
    data: { email, password: PASSWORD, organization_name: "Accesibilidad E2E" },
  });
  expect(regRes.status()).toBe(201);

  await page.goto("/login");
  const loginScan = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
  const loginSevere = loginScan.violations.filter((v) => v.impact === "critical" || v.impact === "serious");
  expect(loginSevere, JSON.stringify(loginSevere, null, 2)).toEqual([]);

  await page.getByLabel("Correo electrónico").fill(email);
  await page.getByLabel("Contraseña").fill(PASSWORD);
  await page.getByRole("button", { name: "Entrar al panel" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);

  for (const path of ["/dashboard", "/documents", "/assistant", "/review", "/billing", "/privacy", "/onboarding"]) {
    await page.goto(path);
    await page.waitForTimeout(400);
    const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    const severe = results.violations.filter((v) => v.impact === "critical" || v.impact === "serious");
    expect(severe, `${path} axe severe violations: ${JSON.stringify(severe.map((v) => v.id))}`).toEqual([]);
  }

  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/onboarding");
  await page.waitForTimeout(400);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(1);
});

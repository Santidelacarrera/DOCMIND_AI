import { expect, test } from "@playwright/test";

const API = process.env.E2E_API_URL ?? "http://localhost:8000";

test("public privacy page renders notice and authenticated user can inspect posture, export JSON, and erase history", async ({
  page,
  request,
}) => {
  await page.goto("/privacy");
  await expect(page.getByRole("heading", { name: /Privacidad y derechos ARCOP/i })).toBeVisible();
  await expect(page.getByText(/Ley N° 21\.719/i).first()).toBeVisible();
  await expect(page.getByRole("link", { name: /Iniciar sesión para gestionar derechos de privacidad/i })).toBeVisible();

  const email = `privacy-e2e-${Date.now()}@example.com`;
  const password = "correct-horse-battery-staple";
  const reg = await request.post(`${API}/api/v1/auth/register`, {
    data: { email, password, organization_name: "Privacy E2E Org" },
  });
  expect(reg.status()).toBe(201);

  await page.goto("/login?next=/privacy");
  await page.getByLabel("Correo electrónico").fill(email);
  await page.getByLabel("Contraseña").fill(password);
  await page.getByRole("button", { name: "Entrar al panel" }).click();
  await expect(page).toHaveURL(/\/privacy$/);

  await expect(page.getByRole("heading", { name: /Postura de privacidad de la organización/i })).toBeVisible();
  await expect(page.getByRole("heading", { name: /Controles de autoservicio ARCOP/i })).toBeVisible();

  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: /Descargar mis datos \(JSON\)/i }).click(),
  ]);
  expect(download.suggestedFilename()).toMatch(/^docmind-privacidad-.*\.json$/);
  await expect(page.getByRole("status")).toContainText(/cl-21719-v1/i);

  await page.getByRole("button", { name: /Eliminar mi historial y conversaciones/i }).click();
  await page.getByRole("button", { name: /Confirmar eliminación permanente/i }).click();
  await expect(page.getByRole("status")).toContainText(/Eliminados \d+ registro\(s\) de consultas/i);
});

import { expect, test } from "@playwright/test";

const API = process.env.E2E_API_URL ?? "http://localhost:8000";
const password = "correct-horse-battery-staple";

test("owner can manage billing plans, sandbox checkout, and project-scoped webhooks", async ({ page }) => {
  const email = `billing-e2e-${Date.now()}@example.com`;
  await page.request.post(`${API}/api/v1/auth/register`, {
    data: { email, password, organization_name: "Billing E2E" },
  });

  await page.goto("/login");
  await page.getByLabel("Correo electrónico").fill(email);
  await page.getByLabel("Contraseña").fill(password);
  await page.getByRole("button", { name: "Entrar al panel" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);

  await page.goto("/billing");
  await expect(page.getByRole("heading", { name: "Facturación, suscripción y llaves API" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Planes disponibles" })).toBeVisible();

  const starterCard = page.locator("article", { hasText: "Starter" });
  await starterCard.getByRole("button", { name: "Activar en Sandbox" }).click();
  await expect(page.getByRole("status")).toContainText("Plan actualizado a STARTER");

  await page.getByRole("button", { name: "Generar orden Sandbox" }).click();
  await expect(page.getByRole("status")).toContainText("Sesión Sandbox creada");
  await expect(page.getByRole("heading", { name: "Historial de transacciones" })).toBeVisible();

  await page.goto("/documents");
  await page.getByLabel("Crear nuevo proyecto o expediente").fill("Webhook Scope Alpha");
  await page.getByRole("button", { name: "Crear proyecto" }).click();
  await expect(page.getByRole("status")).toContainText('Proyecto "Webhook Scope Alpha" creado');

  await page.goto("/webhooks");
  await expect(page.getByRole("heading", { name: "Webhooks firmados con HMAC" })).toBeVisible();
  await page.getByLabel("URL de destino (HTTPS)").fill("https://1.1.1.1/docmind-e2e");
  await page.getByLabel("Descripción (opcional)").fill("Project-scoped E2E hook");
  await expect(page.getByLabel("Webhook Scope Alpha")).toBeVisible();
  await page.getByLabel("Webhook Scope Alpha").check();
  await page.getByRole("button", { name: "Crear webhook" }).click();

  await expect(page.getByRole("status")).toContainText("Webhook creado. Guarda ahora el secreto de firma");
  await expect(page.getByText("https://1.1.1.1/docmind-e2e")).toBeVisible();
  await expect(page.getByText("Proyectos: 1")).toBeVisible();

  await page.getByRole("button", { name: "Eliminar" }).first().click();
  await expect(page.getByRole("status")).toHaveText("Webhook eliminado.");
});

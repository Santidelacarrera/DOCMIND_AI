import { expect, test } from "./test";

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
  await expect(page.getByRole("heading", { name: "Plan y facturación" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Planes", exact: true })).toBeVisible();

  const starterCard = page.locator("article", { hasText: "Starter" });
  await starterCard.getByRole("button", { name: "Probar Starter" }).click();
  await expect(page.getByRole("status")).toContainText("Plan de prueba: Starter");

  await page.getByText("Simular un pago").click();
  await page.getByRole("button", { name: "Hacer un pago de prueba" }).click();
  await expect(page.getByRole("status")).toContainText("Pago de prueba creado, no se cobró nada");
  await expect(page.getByRole("heading", { name: "Pagos" })).toBeVisible();

  await page.goto("/documents");
  await page.getByLabel("Nombre del cliente, la causa o el mes").fill("Webhook Scope Alpha");
  await page.getByRole("button", { name: "Crear proyecto" }).click();
  await expect(page.getByRole("status")).toContainText('Proyecto "Webhook Scope Alpha" creado');

  await page.goto("/webhooks");
  await expect(page.getByRole("heading", { name: "Conexiones", exact: true })).toBeVisible();
  await page.getByLabel("Dirección que recibe el aviso").fill("https://1.1.1.1/docmind-e2e");
  await page.getByLabel("Para qué es (opcional)").fill("Project-scoped E2E hook");
  await page.getByText("Solo de algunos proyectos").click();
  await expect(page.getByLabel("Webhook Scope Alpha")).toBeVisible();
  await page.getByLabel("Webhook Scope Alpha").check();
  await page.getByRole("button", { name: "Crear conexión" }).click();

  await expect(page.getByRole("status")).toContainText("Conexión creada. Copia ahora su clave de firma");
  await expect(page.getByText("https://1.1.1.1/docmind-e2e")).toBeVisible();
  await expect(page.getByText("Solo de Webhook Scope Alpha")).toBeVisible();

  await page.getByLabel("Opciones de Project-scoped E2E hook").click();
  await page.getByRole("button", { name: "Eliminar la conexión con Project-scoped E2E hook" }).click();
  await expect(page.getByRole("status")).toHaveText("Conexión eliminada.");
});

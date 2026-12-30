import { expect, test } from "./test";

import { pdf } from "./fixtures";

const API = process.env.E2E_API_URL ?? "http://localhost:8000";
const password = "correct-horse-battery-staple";

test("a user can create a project, upload, see status and delete a document", async ({ page }) => {
  const email = `delete-e2e-${Date.now()}@example.com`;
  await page.request.post(`${API}/api/v1/auth/register`, {
    data: { email, password, organization_name: "Delete E2E" },
  });
  await page.goto("/login");
  await page.getByLabel("Correo electrónico").fill(email);
  await page.getByLabel("Contraseña").fill(password);
  await page.getByRole("button", { name: "Entrar al panel" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);

  await page.goto("/documents");
  await page.getByLabel("Nombre del cliente, la causa o el mes").fill("Created in UI");
  await page.getByRole("button", { name: "Crear proyecto" }).click();
  await expect(page.getByRole("status")).toContainText('Proyecto "Created in UI" creado');

  await page.getByLabel("Seleccionar archivos").setInputFiles({ name: "ui-upload.pdf", mimeType: "application/pdf", buffer: pdf });
  await page.getByRole("button", { name: "Subir", exact: true }).click();
  await expect(page.getByRole("link", { name: "ui-upload.pdf" })).toBeVisible();

  await page.getByLabel("Opciones de ui-upload.pdf").click();
  await page.getByRole("button", { name: "Eliminar ui-upload.pdf" }).click();
  await expect(page.getByRole("link", { name: "ui-upload.pdf" })).toHaveCount(0);
});

test("signing out ends the session", async ({ page }) => {
  const email = `signout-e2e-${Date.now()}@example.com`;
  await page.request.post(`${API}/api/v1/auth/register`, {
    data: { email, password, organization_name: "Signout E2E" },
  });
  await page.goto("/login");
  await page.getByLabel("Correo electrónico").fill(email);
  await page.getByLabel("Contraseña").fill(password);
  await page.getByRole("button", { name: "Entrar al panel" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await page.getByRole("button", { name: "Cerrar sesión" }).first().click();
  await expect(page).toHaveURL(/\/login$/);
  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { name: "Sesión requerida" })).toBeVisible();
});

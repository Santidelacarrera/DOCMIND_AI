import { expect, test } from "./test";

const API = process.env.E2E_API_URL ?? "http://localhost:8000";

const pdf = Buffer.from(
  "JVBERi0xLjMKJeLjz9MKMSAwIG9iago8PAovUHJvZHVjZXIgKHB5cGRmKQo+PgplbmRvYmoKMiAwIG9iago8PAovVHlwZSAvUGFnZXMKL0NvdW50IDEKL0tpZHMgWyA0IDAgUiBdCj4+CmVuZG9iagozIDAgb2JqCjw8Ci9UeXBlIC9DYXRhbG9nCi9QYWdlcyAyIDAgUgo+PgplbmRvYmoKNCAwIG9iago8PAovVHlwZSAvUGFnZQovUmVzb3VyY2VzIDw8Cj4+Ci9NZWRpYUJveCBbIDAuMCAwLjAgNjEyIDc5MiBdCi9QYXJlbnQgMiAwIFIKPj4KZW5kb2JqCnhyZWYKMCA1CjAwMDAwMDAwMDAgNjU1MzUgZiAKMDAwMDAwMDAxNSAwMDAwMCBuIAowMDAwMDAwMDU0IDAwMDAwIG4gCjAwMDAwMDAxMTMgMDAwMDAgbiAKMDAwMDAwMDE2MiAwMDAwMCBuIAp0cmFpbGVyCjw8Ci9TaXplIDUKL1Jvb3QgMyAwIFIKL0luZm8gMSAwIFIKPj4Kc3RhcnR4cmVmCjI1NgolJUVPRgo=",
  "base64",
);

test("upload, extraction edit, and XLSX export use the real processing pipeline", async ({ page, request }) => {
  const email = `document-e2e-${Date.now()}@example.com`;
  const password = "correct-horse-battery-staple";
  const registered = await request.post(`${API}/api/v1/auth/register`, {
    data: { email, password, organization_name: "Document E2E" },
  });
  const account = await registered.json();
  const project = await request.post(
    `${API}/api/v1/projects?organization_id=${account.organization_id}&name=E2E`,
    { headers: { Authorization: `Bearer ${account.access_token}` } },
  );
  expect(project.status()).toBe(201);

  await page.goto("/login");
  await page.getByLabel("Correo electrónico").fill(email);
  await page.getByLabel("Contraseña").fill(password);
  await page.getByRole("button", { name: "Entrar al panel" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await page.goto("/documents");

  await page.waitForFunction(() => {
    const select = document.querySelector("#upload-project-select") as HTMLSelectElement | null;
    return !!select && Array.from(select.options).some((option) => option.textContent?.includes("E2E"));
  });
  // Where to keep the file is asked once a file has been chosen.
  await page.getByLabel("Seleccionar archivos").setInputFiles({ name: "test-document.pdf", mimeType: "application/pdf", buffer: pdf });
  await page.locator("#upload-project-select").selectOption({ label: "E2E" });
  await page.getByRole("button", { name: "Subir", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("1 archivo subido");

  const documentLink = page.getByRole("link", { name: "test-document.pdf" });
  await expect(documentLink).toBeVisible();
  await documentLink.click();

  await expect(page.getByText("customer_name", { exact: true })).toBeVisible({ timeout: 20_000 });
  await expect(page.getByLabel("Valor de customer_name")).toHaveValue("Juan Pérez");
  const customerField = page.locator(".field").filter({ hasText: "customer_name" });
  await customerField.getByLabel("Valor de customer_name").fill("Pedro González");
  // Wait for the PATCH to answer before reloading: a reload that wins the race drops the edit.
  const saved = page.waitForResponse(
    (r) => r.url().includes("/api/v1/extraction-fields/") && r.request().method() === "PATCH",
  );
  await customerField.getByRole("button", { name: "Guardar" }).click();
  expect((await saved).ok()).toBe(true);
  await page.reload();
  await expect(page.getByLabel("Valor de customer_name")).toHaveValue("Pedro González", { timeout: 20_000 });

  const downloadPromise = page.waitForEvent("download");
  await page.getByLabel("Exportar extracción").selectOption("xlsx");
  await page.getByRole("button", { name: "Exportar", exact: true }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/\.xlsx$/);
  expect((await download.createReadStream())?.readable).toBeTruthy();
});

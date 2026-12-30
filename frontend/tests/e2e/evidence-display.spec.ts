import { expect, test } from "./test";

const API = process.env.E2E_API_URL ?? "http://localhost:8000";

const pdf = Buffer.from(
  "JVBERi0xLjMKJeLjz9MKMSAwIG9iago8PAovUHJvZHVjZXIgKHB5cGRmKQo+PgplbmRvYmoKMiAwIG9iago8PAovVHlwZSAvUGFnZXMKL0NvdW50IDEKL0tpZHMgWyA0IDAgUiBdCj4+CmVuZG9iagozIDAgb2JqCjw8Ci9UeXBlIC9DYXRhbG9nCi9QYWdlcyAyIDAgUgo+PgplbmRvYmoKNCAwIG9iago8PAovVHlwZSAvUGFnZQovUmVzb3VyY2VzIDw8Cj4+Ci9NZWRpYUJveCBbIDAuMCAwLjAgNjEyIDc5MiBdCi9QYXJlbnQgMiAwIFIKPj4KZW5kb2JqCnhyZWYKMCA1CjAwMDAwMDAwMDAgNjU1MzUgZiAKMDAwMDAwMDAxNSAwMDAwMCBuIAowMDAwMDAwMDU0IDAwMDAwIG4gCjAwMDAwMDAxMTMgMDAwMDAgbiAKMDAwMDAwMDE2MiAwMDAwMCBuIAp0cmFpbGVyCjw8Ci9TaXplIDUKL1Jvb3QgMyAwIFIKL0luZm8gMSAwIFIKPj4Kc3RhcnR4cmVmCjI1NgolJUVPRgo=",
  "base64",
);

test("extracted values show their verification status and an uncalibrated-score warning", async ({ page, request }) => {
  const email = `evidence-e2e-${Date.now()}@example.com`;
  const password = "correct-horse-battery-staple";
  const registered = await request.post(`${API}/api/v1/auth/register`, {
    data: { email, password, organization_name: "Evidence E2E" },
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
  await page.getByLabel("Seleccionar archivos").setInputFiles({ name: "evidence.pdf", mimeType: "application/pdf", buffer: pdf });
  await page.locator("#upload-project-select").selectOption({ label: "E2E" });
  await page.getByRole("button", { name: "Subir", exact: true }).click();
  await page.getByRole("link", { name: "evidence.pdf" }).click();

  await expect(page.getByText("customer_name", { exact: true })).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText("Sin comprobar.").first()).toBeVisible();
  await expect(page.getByRole("status").filter({ hasText: "No aparece en el documento." }).first()).toBeVisible();
  // A score is never on screen without the warning about what it is worth.
  await expect(page.getByText(/^\d+%$/)).toHaveCount(0);
  await page.getByRole("button", { name: "Ver porcentajes de lectura" }).click();
  await expect(page.getByText(/^\d+%$/).first()).toBeVisible();
  await expect(page.getByText(/no calibrado/)).toBeVisible();

  // A reading that ends with no values keeps its remarks and can still be approved.
  await page.route(/\/api\/v1\/documents\/[^/]+\/extraction\?/, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    const issues = [{ field: null, rule: "schema", message: "'total' is a required property" }];
    await route.fulfill({ response, json: { ...body, fields: [], validation_issues: issues } });
  });
  await page.reload();
  await expect(page.getByText("No se encontraron datos")).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText("Falta aprobar", { exact: true })).toBeVisible();
  await expect(page.getByText("Falta: Total")).toBeVisible();
  await expect(page.getByRole("button", { name: "Aprobar revisión" })).toBeVisible();
});

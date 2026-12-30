import { expect, test } from "./test";

const API = process.env.E2E_API_URL ?? "http://localhost:8000";
const password = "correct-horse-battery-staple";

test("user can compare processed documents and generate a project summary on /intelligence", async ({
  page,
  request,
}) => {
  const email = `intel-e2e-${Date.now()}@example.com`;
  const regRes = await request.post(`${API}/api/v1/auth/register`, {
    data: { email, password, organization_name: "Intelligence E2E" },
  });
  expect(regRes.ok()).toBeTruthy();
  const account = (await regRes.json()) as { access_token: string; organization_id: string };
  const auth = { Authorization: `Bearer ${account.access_token}` };
  const orgId = account.organization_id;

  const projRes = await request.post(
    `${API}/api/v1/projects?organization_id=${orgId}&name=${encodeURIComponent("Contracts E2E")}`,
    { headers: auth },
  );
  expect(projRes.ok()).toBeTruthy();
  const project = (await projRes.json()) as { id: string };

  const up1 = await request.post(
    `${API}/api/v1/documents?organization_id=${orgId}&project_id=${project.id}`,
    {
      headers: auth,
      multipart: {
        file: {
          name: "contract-a.txt",
          mimeType: "text/plain",
          buffer: Buffer.from("Contract A. Monthly rent is USD 1200. Effective date 2026-01-01. Notice period 30 days."),
        },
      },
    },
  );
  expect(up1.status()).toBe(202);

  const up2 = await request.post(
    `${API}/api/v1/documents?organization_id=${orgId}&project_id=${project.id}`,
    {
      headers: auth,
      multipart: {
        file: {
          name: "contract-b.txt",
          mimeType: "text/plain",
          buffer: Buffer.from("Contract B. Monthly rent is USD 1500. Effective date 2026-02-01. Notice period 60 days."),
        },
      },
    },
  );
  expect(up2.status()).toBe(202);

  await expect
    .poll(
      async () => {
        const res = await request.get(`${API}/api/v1/documents?organization_id=${orgId}`, { headers: auth });
        if (!res.ok()) return 0;
        const docs = (await res.json()) as { status: string }[];
        return docs.filter((d) => d.status === "COMPLETED").length;
      },
      { timeout: 30_000 },
    )
    .toBe(2);

  await page.goto("/login");
  await page.getByLabel("Correo electrónico").fill(email);
  await page.getByLabel("Contraseña").fill(password);
  await page.getByRole("button", { name: "Entrar al panel" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);

  await page.goto("/intelligence");
  await expect(
    page.getByRole("heading", { name: "Comparar", exact: true }),
  ).toBeVisible();

  await expect(page.getByLabel("contract-a.txt")).toBeVisible();
  await expect(page.getByLabel("contract-b.txt")).toBeVisible();
  await page.getByLabel("contract-a.txt").check();
  await page.getByLabel("contract-b.txt").check();
  await page.getByText("Enfocar en un tema").click();
  await page.getByLabel("Tema", { exact: true }).fill("rent");
  await page.getByRole("button", { name: "Comparar", exact: true }).click();

  await expect(page.getByRole("heading", { name: "2 documentos comparados" })).toBeVisible();

  // Clause diff with severity, and a real DOCX/PDF export of the same comparison.
  await expect(page.getByRole("heading", { name: "Diferencias por cláusula" })).toBeVisible();
  await expect(page.locator(".badge", { hasText: "Severidad alta" }).first()).toBeVisible();
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Descargar PDF" }).click(),
  ]);
  expect(download.suggestedFilename()).toBe("comparacion-documind.pdf");

  await page.getByText("Resumir un proyecto completo").click();
  await page.getByRole("button", { name: "Resumir proyecto" }).click();
  const projectSummary = page.locator("pre", { hasText: /Según 2 documentos/ });
  await expect(projectSummary).toBeVisible();
  await expect(projectSummary).toContainText("Monthly rent is USD 1500");
});

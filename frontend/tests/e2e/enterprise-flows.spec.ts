import { expect, test } from "./test";

const API = process.env.E2E_API_URL ?? "http://localhost:8000";
const PASSWORD = "correct-horse-battery-staple";

test("onboarding, Ctrl+K command palette, settings MFA setup, review, audit and version diff work", async ({
  page,
  request,
}) => {
  const email = `enterprise-e2e-${Date.now()}@example.com`;
  const regRes = await request.post(`${API}/api/v1/auth/register`, {
    data: { email, password: PASSWORD, organization_name: "Enterprise E2E" },
  });
  expect(regRes.status()).toBe(201);
  const account = (await regRes.json()) as { access_token: string; organization_id: string };
  const auth = { Authorization: `Bearer ${account.access_token}` };
  const orgId = account.organization_id;

  const projRes = await request.post(
    `${API}/api/v1/projects?organization_id=${orgId}&name=${encodeURIComponent("Contratos Legales")}`,
    { headers: auth },
  );
  expect(projRes.status()).toBe(201);
  const project = (await projRes.json()) as { id: string };

  const up1 = await request.post(
    `${API}/api/v1/documents?organization_id=${orgId}&project_id=${project.id}`,
    {
      headers: auth,
      multipart: {
        file: {
          name: "acuerdo.txt",
          mimeType: "text/plain",
          buffer: Buffer.from("Clausula 1: Plazo 30 dias.\nClausula 2: Monto 100 UF."),
        },
      },
    },
  );
  expect(up1.status()).toBe(202);
  const docId = ((await up1.json()) as { document_id: string }).document_id;

  await expect
    .poll(
      async () => {
        const s = await request.get(`${API}/api/v1/documents/${docId}/status?organization_id=${orgId}`, { headers: auth });
        return s.ok() ? ((await s.json()) as { status: string }).status : "PENDING";
      },
      { timeout: 30_000 },
    )
    .toBe("COMPLETED");

  const up2 = await request.post(
    `${API}/api/v1/documents/${docId}/versions?organization_id=${orgId}`,
    {
      headers: auth,
      multipart: {
        file: {
          name: "acuerdo.txt",
          mimeType: "text/plain",
          buffer: Buffer.from("Clausula 1: Plazo 60 dias.\nClausula 2: Monto 100 UF.\nClausula 3: Garantia."),
        },
      },
    },
  );
  expect(up2.status()).toBe(202);
  await expect
    .poll(
      async () => {
        const s = await request.get(`${API}/api/v1/documents/${docId}/status?organization_id=${orgId}`, { headers: auth });
        return s.ok() ? ((await s.json()) as { status: string }).status : "PENDING";
      },
      { timeout: 30_000 },
    )
    .toBe("COMPLETED");

  await page.goto("/login");
  await page.getByLabel("Correo electrónico").fill(email);
  await page.getByLabel("Contraseña").fill(PASSWORD);
  await page.getByRole("button", { name: "Entrar al panel" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);

  // Onboarding route renders cleanly
  await page.goto("/onboarding");
  await expect(page.getByRole("heading", { name: "Primeros pasos" })).toBeVisible();

  // Command palette (Ctrl+K) navigates cleanly to /projects
  await page.keyboard.press("Control+k");
  const cmdInput = page.getByRole("searchbox", { name: /Buscar vista, documento o proyecto/i });
  await expect(cmdInput).toBeVisible();
  await cmdInput.fill("Proyectos");
  await page.getByRole("option", { name: /Proyectos y expedientes/i }).click();
  await expect(page).toHaveURL(/\/projects$/);

  // Settings MFA secret generation
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Ajustes" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Verificación en dos pasos" })).toBeVisible();
  await page.getByRole("button", { name: "Activar la verificación" }).click();
  await expect(page.getByText(/Escribe esta clave en la app:/i)).toBeVisible();

  // Review & Audit render cleanly
  await page.goto("/review");
  await expect(page.getByRole("heading", { name: "Bandeja de revisión humana" })).toBeVisible();
  await page.goto("/audit");
  await expect(page.getByRole("heading", { name: "Auditoría y cola de procesamiento" })).toBeVisible();

  // Version diff viewer in document detail
  await page.goto(`/documents/${docId}`);
  await page.getByRole("button", { name: /Versiones \(2\)/i }).click();
  await page.getByRole("button", { name: "Ver diferencias" }).click();
  await expect(page.getByText(/\+Clausula 1: Plazo 60 dias\./)).toBeVisible();
  await expect(page.getByText(/-Clausula 1: Plazo 30 dias\./)).toBeVisible();
});

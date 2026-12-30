import { readFile } from "node:fs/promises";
import { expect, test } from "./test";

const API = process.env.E2E_API_URL ?? "http://localhost:8000";

test("public privacy page renders notice and authenticated user can inspect posture, export JSON, and erase history", async ({
  page,
  request,
}) => {
  await page.goto("/privacy");
  await expect(page.getByRole("heading", { name: /Privacidad y derechos ARCOP/i })).toBeVisible();
  await expect(page.getByText(/Ley N° 21\.719/i).first()).toBeVisible();
  await expect(page.getByRole("link", { name: /Iniciar sesión para ver o borrar tus datos/i })).toBeVisible();

  const email = `privacy-e2e-${Date.now()}@example.com`;
  const password = "correct-horse-battery-staple";
  const reg = await request.post(`${API}/api/v1/auth/register`, {
    data: { email, password, organization_name: "Privacy E2E Org" },
  });
  expect(reg.status()).toBe(201);
  const account = (await reg.json()) as { access_token: string; organization_id: string };
  // One question in the history, so the page has a known number to report when it is erased.
  const asked = await request.post(`${API}/api/v1/ask?organization_id=${account.organization_id}`, {
    headers: { Authorization: `Bearer ${account.access_token}` },
    data: { question: "Cuantos dias de vacaciones tienen los empleados?", document_ids: [] },
  });
  expect(asked.status()).toBe(200);

  await page.goto("/login?next=/privacy");
  await page.getByLabel("Correo electrónico").fill(email);
  await page.getByLabel("Contraseña").fill(password);
  await page.getByRole("button", { name: "Entrar al panel" }).click();
  await expect(page).toHaveURL(/\/privacy$/);

  await expect(page.getByRole("heading", { name: /Cómo se cuidan los datos de tu empresa/i })).toBeVisible();
  await expect(page.getByRole("heading", { name: /Tus derechos ARCOP/i })).toBeVisible();

  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: /Descargar mis datos \(JSON\)/i }).click(),
  ]);
  expect(download.suggestedFilename()).toMatch(/^docmind-privacidad-.*\.json$/);
  const exported = JSON.parse(await readFile(await download.path(), "utf8")) as {
    schema_version: string;
    query_history: unknown[];
  };
  expect(exported.schema_version).toBe("cl-21719-v1");
  expect(exported.query_history).toHaveLength(1);
  await expect(page.getByRole("status")).toHaveText("Copia descargada (formato cl-21719-v1).");

  await page.getByRole("button", { name: /Borrar mi historial/i }).click();
  await page.getByRole("button", { name: /Sí, borrar para siempre/i }).click();
  await expect(page.getByRole("status")).toHaveText("Historial borrado: 1 consulta y 0 conversaciones.");
});

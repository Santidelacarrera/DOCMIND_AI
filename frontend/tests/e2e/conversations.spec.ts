import { expect, test } from "./test";

const API = process.env.E2E_API_URL ?? "http://localhost:8000";

const policy = Buffer.from(
  "JVBERi0xLjQKJeLjz9MKMSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgMiAwIFIgPj4KZW5kb2JqCjIgMCBvYmoKPDwgL1R5cGUgL1BhZ2VzIC9LaWRzIFs1IDAgUiA3IDAgUl0gL0NvdW50IDIgPj4KZW5kb2JqCjMgMCBvYmoKPDwgL1R5cGUgL0ZvbnQgL1N1YnR5cGUgL1R5cGUxIC9CYXNlRm9udCAvSGVsdmV0aWNhIC9FbmNvZGluZyAvV2luQW5zaUVuY29kaW5nID4+CmVuZG9iago0IDAgb2JqCjw8IC9MZW5ndGggMTA5ID4+CnN0cmVhbQpCVAovRjEgMTEgVGYKMTggVEwKNTYgNzQwIFRkCihQT0xJVElDQSBERSBWQUNBQ0lPTkVTKSBUaiBUKgooRG9jdW1lbnRvIGZpY3RpY2lvIHBhcmEgbGEgcHJ1ZWJhIGUyZS4pIFRqIFQqCkVUCmVuZHN0cmVhbQplbmRvYmoKNSAwIG9iago8PCAvVHlwZSAvUGFnZSAvUGFyZW50IDIgMCBSIC9NZWRpYUJveCBbMCAwIDYxMiA3OTJdIC9SZXNvdXJjZXMgPDwgL0ZvbnQgPDwgL0YxIDMgMCBSID4+ID4+IC9Db250ZW50cyA0IDAgUiA+PgplbmRvYmoKNiAwIG9iago8PCAvTGVuZ3RoIDExMSA+PgpzdHJlYW0KQlQKL0YxIDExIFRmCjE4IFRMCjU2IDc0MCBUZAooTG9zIGVtcGxlYWRvcyB0aWVuZW4gZGVyZWNobyBhIDIzIGRpYXMgbGFib3JhYmxlcyBkZSB2YWNhY2lvbmVzIGFsIGFuby4pIFRqIFQqCkVUCmVuZHN0cmVhbQplbmRvYmoKNyAwIG9iago8PCAvVHlwZSAvUGFnZSAvUGFyZW50IDIgMCBSIC9NZWRpYUJveCBbMCAwIDYxMiA3OTJdIC9SZXNvdXJjZXMgPDwgL0ZvbnQgPDwgL0YxIDMgMCBSID4+ID4+IC9Db250ZW50cyA2IDAgUiA+PgplbmRvYmoKeHJlZgowIDgKMDAwMDAwMDAwMCA2NTUzNSBmIAowMDAwMDAwMDE1IDAwMDAwIG4gCjAwMDAwMDAwNjQgMDAwMDAgbiAKMDAwMDAwMDEyNyAwMDAwMCBuIAowMDAwMDAwMjI0IDAwMDAwIG4gCjAwMDAwMDAzODQgMDAwMDAgbiAKMDAwMDAwMDUxMCAwMDAwMCBuIAowMDAwMDAwNjcyIDAwMDAwIG4gCnRyYWlsZXIKPDwgL1NpemUgOCAvUm9vdCAxIDAgUiA+PgpzdGFydHhyZWYKNzk4CiUlRU9GCg==",
  "base64",
);

test("a private conversation answers with a citation, keeps its turns and can be deleted", async ({ page, request }) => {
  const email = `conv-e2e-${Date.now()}@example.com`;
  const password = "correct-horse-battery-staple";
  const account = await (
    await request.post(`${API}/api/v1/auth/register`, { data: { email, password, organization_name: "Conv E2E" } })
  ).json();
  const auth = { Authorization: `Bearer ${account.access_token}` };
  const org = account.organization_id;
  const project = await (
    await request.post(`${API}/api/v1/projects?organization_id=${org}&name=Conv`, { headers: auth })
  ).json();
  const upload = await request.post(`${API}/api/v1/documents?organization_id=${org}&project_id=${project.id}`, {
    headers: auth,
    multipart: { file: { name: "politica_conv.pdf", mimeType: "application/pdf", buffer: policy } },
  });
  expect(upload.status()).toBe(202);
  const question = "Cuantos dias de vacaciones tienen los empleados?";
  await expect
    .poll(
      async () => {
        const res = await request.post(`${API}/api/v1/ask?organization_id=${org}`, { headers: auth, data: { question } });
        return res.ok() ? (await res.json()).abstained : `HTTP ${res.status()}`;
      },
      { timeout: 60_000, intervals: [2_000] },
    )
    .toBe(false);

  await page.goto("/login");
  await page.getByLabel("Correo electrónico").fill(email);
  await page.getByLabel("Contraseña").fill(password);
  await page.getByRole("button", { name: "Entrar al panel" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);

  await page.goto("/conversations");
  await page.getByRole("button", { name: "Nueva conversación" }).click();
  await page.getByLabel("Sigue preguntando en esta conversación").fill(question);
  await page.getByRole("button", { name: "Preguntar", exact: true }).click();
  await expect(page.getByText("23 dias laborables").first()).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole("link", { name: "politica_conv.pdf, página 2" })).toBeVisible();
  await expect(page.getByRole("button", { name: /2 mensajes/ })).toBeVisible();

  // The row asks before it deletes: until someone says so, the conversation stays.
  await page.getByLabel(/^Opciones de la conversación/).first().click();
  await page.getByRole("button", { name: /^Borrar la conversación/ }).click();
  await expect(page.getByText(/^¿Borrar la del/)).toBeVisible();
  await page.getByRole("button", { name: "Cancelar" }).click();
  await expect(page.getByRole("button", { name: /2 mensajes/ })).toBeVisible();
  await page.getByLabel(/^Opciones de la conversación/).first().click();
  await page.getByRole("button", { name: /^Borrar la conversación/ }).click();
  await page.getByRole("button", { name: "Borrar", exact: true }).click();
  // The question stays until the server has deleted it; the row was already hidden behind it.
  await expect(page.getByText(/^¿Borrar la del/)).toHaveCount(0);
  await expect(page.getByRole("button", { name: /2 mensajes/ })).toHaveCount(0);
  const listed = await request.get(`${API}/api/v1/conversations?organization_id=${org}`, { headers: auth });
  expect(await listed.json()).toEqual([]);
});

test("a new version of a document is uploaded from its page and reprocessed", async ({ page, request }) => {
  const email = `version-e2e-${Date.now()}@example.com`;
  const password = "correct-horse-battery-staple";
  const account = await (
    await request.post(`${API}/api/v1/auth/register`, { data: { email, password, organization_name: "Version E2E" } })
  ).json();
  const auth = { Authorization: `Bearer ${account.access_token}` };
  const org = account.organization_id;
  const project = await (
    await request.post(`${API}/api/v1/projects?organization_id=${org}&name=Version`, { headers: auth })
  ).json();
  const upload = await request.post(`${API}/api/v1/documents?organization_id=${org}&project_id=${project.id}`, {
    headers: auth,
    multipart: { file: { name: "politica_v1.pdf", mimeType: "application/pdf", buffer: policy } },
  });
  const documentId: string = (await upload.json()).document_id;
  await expect
    .poll(async () => (await (await request.get(
      `${API}/api/v1/documents/${documentId}/status?organization_id=${org}`, { headers: auth })).json()).status,
    { timeout: 60_000, intervals: [2_000] })
    .toBe("COMPLETED");

  await page.goto("/login");
  await page.getByLabel("Correo electrónico").fill(email);
  await page.getByLabel("Contraseña").fill(password);
  await page.getByRole("button", { name: "Entrar al panel" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await page.goto(`/documents/${documentId}`);
  await page.getByRole("button", { name: "Etiquetas" }).click();

  await page.getByLabel(/Subir nueva versión/).setInputFiles({ name: "politica_v1.pdf", mimeType: "application/pdf", buffer: policy });
  await expect(page.getByText("Este archivo ya corresponde a la versión actual.")).toBeVisible({ timeout: 15_000 });
  const changed = Buffer.concat([policy, Buffer.from("\n% v2\n")]);
  await page.getByLabel(/Subir nueva versión/).setInputFiles({ name: "politica_v2.pdf", mimeType: "application/pdf", buffer: changed });
  await expect(page.getByText(/Nueva versión subida/)).toBeVisible({ timeout: 15_000 });
  await expect
    .poll(async () => (await (await request.get(`${API}/api/v1/documents/${documentId}?organization_id=${org}`, {
      headers: auth })).json()).filename, { timeout: 30_000 })
    .toBe("politica_v2.pdf");
});

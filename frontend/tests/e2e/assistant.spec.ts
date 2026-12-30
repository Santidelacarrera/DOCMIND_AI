import { expect, test } from "./test";

const API = process.env.E2E_API_URL ?? "http://localhost:8000";
const PASSWORD = "correct-horse-battery-staple";

const SAMPLE_DTE_XML = `<?xml version="1.0" encoding="UTF-8"?>
<DTE xmlns="http://www.sii.cl/SiiDte" version="1.0">
  <Documento ID="F4821T33">
    <Encabezado>
      <IdDoc><TipoDTE>33</TipoDTE><Folio>4821</Folio><FchEmis>2026-11-20</FchEmis></IdDoc>
      <Emisor><RUTEmisor>11111111-1</RUTEmisor><RznSoc>Servicios Andinos SpA</RznSoc></Emisor>
      <Receptor><RUTRecep>11111111-1</RUTRecep><RznSocRecep>Comercial Sur Ltda</RznSocRecep></Receptor>
      <Totales><MntNeto>100000</MntNeto><TasaIVA>19</TasaIVA><IVA>19000</IVA><MntTotal>119000</MntTotal></Totales>
    </Encabezado>
    <Detalle><NroLinDet>1</NroLinDet><NmbItem>Licencia Empresarial</NmbItem><QtyItem>1</QtyItem><PrcItem>100000</PrcItem><MontoItem>100000</MontoItem></Detalle>
  </Documento>
</DTE>`;

test("the assistant cites SII DTE XML with its version, abstains safely and exports the conversation", async ({
  page,
  request,
}) => {
  const email = `assistant-e2e-${Date.now()}@example.com`;
  const regRes = await request.post(`${API}/api/v1/auth/register`, {
    data: { email, password: PASSWORD, organization_name: "Asistente E2E" },
  });
  expect(regRes.status()).toBe(201);
  const account = (await regRes.json()) as { access_token: string; organization_id: string };
  const auth = { Authorization: `Bearer ${account.access_token}` };
  const orgId = account.organization_id;

  const projRes = await request.post(
    `${API}/api/v1/projects?organization_id=${orgId}&name=${encodeURIComponent("Tributaria DTE")}`,
    { headers: auth },
  );
  expect(projRes.status()).toBe(201);
  const project = (await projRes.json()) as { id: string };

  const upRes = await request.post(
    `${API}/api/v1/documents?organization_id=${orgId}&project_id=${project.id}`,
    {
      headers: auth,
      multipart: {
        file: {
          name: "factura_sii_4821.xml",
          mimeType: "application/xml",
          buffer: Buffer.from(SAMPLE_DTE_XML),
        },
      },
    },
  );
  expect(upRes.status()).toBe(202);
  const docId = ((await upRes.json()) as { document_id: string }).document_id;

  await expect
    .poll(
      async () => {
        const s = await request.get(`${API}/api/v1/documents/${docId}/status?organization_id=${orgId}`, {
          headers: auth,
        });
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

  await page.goto("/assistant");
  await expect(page.getByRole("heading", { name: "Preguntar", exact: true })).toBeVisible();

  const input = page.getByLabel("Tu pregunta");
  await input.fill("Cual es el folio y monto total de la factura?");
  await page.getByRole("button", { name: "Preguntar", exact: true }).click();

  const cite = page.locator(".assistant-slip").first();
  await expect(cite).toContainText("factura_sii_4821.xml", { timeout: 20_000 });
  await expect(cite).toContainText("versión 1");

  await input.fill("Que numero de vuelo espacial aparece en la poliza marciana?");
  await page.getByRole("button", { name: "Preguntar", exact: true }).click();
  await expect(page.getByText(/No encuentro información suficiente/i)).toBeVisible({ timeout: 20_000 });

  await expect(page.getByRole("button", { name: "Descargar conversación" })).toBeVisible();
});

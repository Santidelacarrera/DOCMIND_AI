const as = (org) => async (p) => {
  await p.evaluate((o) => sessionStorage.setItem("docmind_active_org", o), org);
  await p.reload({ waitUntil: "networkidle" });
};
export const pages = [
  { name: "proyectos", path: "/projects", do: async (p) => { await p.getByRole("button", { name: "Resumir el proyecto" }).click(); await p.waitForTimeout(300); } },
  { name: "proyectos-vacio", path: "/projects", do: as("o2"), full: false },
  { name: "proyectos-miembro", path: "/projects", do: as("o3"), full: false },
  { name: "personas", path: "/members", do: async (p) => { await p.getByText("Qué puede hacer cada rol").click(); } },
  { name: "personas-miembro", path: "/members", do: as("o3"), full: false },
  { name: "clasificacion", path: "/classification", do: async (p) => {
    await p.getByRole("button", { name: "Editar" }).first().click();
    await p.getByLabel("Documento a probar").selectOption("d1");
    await p.getByRole("button", { name: "Probar con la que estás escribiendo" }).click();
    await p.getByRole("button", { name: "Volver a clasificar" }).click();
    await p.waitForTimeout(400); await p.evaluate(() => window.scrollTo(0, 0)); } },
  { name: "clasificacion-vacio", path: "/classification", do: as("o2") },
  { name: "datos", path: "/schemas" },
  { name: "datos-editar", path: "/schemas", do: async (p) => {
    await p.getByRole("button", { name: "Abrir la versión 2" }).click();
    await p.getByText("Dónde aparece y cuándo revisarlo").nth(3).click();
    await p.getByLabel("Documento para probar").selectOption("d1");
    await p.getByRole("button", { name: "Probar", exact: true }).click();
    await p.waitForTimeout(400); } },
  { name: "datos-error", path: "/schemas", do: async (p) => {
    await p.getByRole("button", { name: "Agregar dato" }).click();
    await p.getByLabel("Qué es").last().selectOption("list");
    await p.getByLabel("Nombre de la lista").fill("Compras"); await p.getByRole("button", { name: "Guardar lista" }).click(); await p.waitForTimeout(300); } },
  { name: "datos-json", path: "/schemas", only: "pc", do: async (p) => { await p.getByText("Para quien conecta otros sistemas").click(); await p.getByRole("button", { name: "Editar el JSON" }).click(); } },
  { name: "datos-vacio", path: "/schemas", do: as("o2"), full: false },
  { name: "reglas", path: "/automations", do: async (p) => {
    await p.getByText("Probarla con un documento").first().click();
    await p.getByLabel("Documento para probar la regla Facturas grandes").selectOption("d2");
    await p.getByRole("button", { name: "Probar", exact: true }).first().click(); await p.waitForTimeout(300); } },
  { name: "reglas-escribir", path: "/automations", do: async (p) => {
    await p.getByText("Escribir una regla").click();
    await p.getByRole("button", { name: "Agregar una condición" }).click();
    await p.getByLabel("Tipo de documento").selectOption("invoice");
    await p.getByRole("button", { name: "Agregar otra condición" }).click();
    await p.getByLabel("Condición 2", { exact: true }).selectOption("field");
    await p.getByLabel("Qué dato").selectOption("monto_total");
    await p.getByLabel("Comparación").selectOption("gt");
    await p.getByLabel("Valor").fill("500.000");
    await p.getByRole("button", { name: "Agregar otra condición" }).click();
    await p.getByLabel("Condición 3", { exact: true }).selectOption("low_confidence");
    await p.getByLabel("Etiqueta", { exact: true }).fill("grande");
    await p.getByRole("button", { name: "Agregar otra acción" }).click();
    await p.getByLabel("Acción 2", { exact: true }).selectOption("send_webhook");
    await p.getByLabel("Webhook registrado").selectOption("h1");
    await p.waitForTimeout(200); } },
  { name: "reglas-aprobacion", path: "/automations", full: false, do: async (p) => { await p.getByText("Probarla con un documento").nth(2).click(); await p.getByText("Escribir una regla").click(); await p.getByLabel("Cuando", { exact: true }).selectOption("approval.completed"); await p.getByRole("button", { name: "Agregar una condición" }).click(); await p.getByLabel("Condición 1", { exact: true }).selectOption("approval_outcome"); await p.getByLabel("Acción 1", { exact: true }).selectOption("set_category"); await p.getByLabel("Tipo que le pone").selectOption("*"); } },
  { name: "reglas-vacio", path: "/automations", do: as("o2") },
  { name: "reglas-miembro", path: "/automations", do: as("o3"), full: false },
  ...["projects", "members", "schemas", "classification", "automations", "audit"].map((r) => ({ name: `angosto-${r}`, path: `/${r}`, only: "cel", full: false, axe: false, do: async (p) => {
    await p.setViewportSize({ width: 375, height: 812 });
    for (const d of await p.locator("main details:not([open]) > summary").all()) if (await d.isVisible()) await d.click();
    if (r === "schemas") { await p.getByRole("button", { name: "Agregar dato" }).click(); await p.getByLabel("Qué es").last().selectOption("list"); await p.getByRole("button", { name: "Agregar columna" }).click(); await p.getByRole("button", { name: "Agregar columna" }).scrollIntoViewIfNeeded(); }
  } })),
  { name: "registro", path: "/audit" },
  { name: "registro-codigos", path: "/audit", full: false, do: async (p) => { await p.getByLabel("Mostrar los códigos").check(); } },
  { name: "registro-lecturas", path: "/audit", full: false, do: async (p) => { await p.getByRole("button", { name: /Lectura de documentos/ }).click(); } },
  { name: "registro-vacio", path: "/audit", do: as("o2"), full: false },
];
// Palabras a la vista en la hoja (sin menú lateral; de un desplegable, solo la opción elegida).
const words = (p) => p.evaluate(() => {
  let n = 0; const w = document.createTreeWalker(document.querySelector("main"), NodeFilter.SHOW_TEXT);
  while (w.nextNode()) { const e = w.currentNode.parentElement;
    if (e.closest(".sr-only")) continue;
    if (e.closest("option")) { if (!e.closest("option").selected || !e.closest("select").checkVisibility()) continue; }
    else if (!e.checkVisibility({ visibilityProperty: true })) continue;
    n += (w.currentNode.textContent.match(/[\p{L}\d][^\s]*/gu) ?? []).length; }
  return n; });
for (const page of pages) {
  const run = page.do;
  page.do = async (p, size) => { const a = await words(p); if (run) await run(p, size); if (size === "pc") console.log("PALABRAS", page.name, a, run ? await words(p) : ""); };
}

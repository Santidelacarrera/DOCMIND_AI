const as = (org) => async (p) => {
  await p.evaluate((o) => sessionStorage.setItem("docmind_active_org", o), org);
  await p.reload({ waitUntil: "networkidle" });
};
const menu = (p, name) => p.getByLabel(name, { exact: true }).click();
const btn = (p, name) => p.getByRole("button", { name, exact: true }).click();
// Una respuesta con error para una llamada (después de cargar la página).
const failing = (p, glob, detail, status = 409) => p.route(glob, (r) => ["GET", "OPTIONS"].includes(r.request().method()) ? r.fallback() : r.fulfill({ status, contentType: "application/json", headers: { "access-control-allow-origin": "http://localhost:3000", "access-control-allow-credentials": "true" }, body: JSON.stringify({ detail }) }));
export const pages = [
  { name: "proyectos", path: "/projects" },
  { name: "proyectos-resumen", path: "/projects", full: false, do: async (p) => { await btn(p, "Resumir"); await p.locator("summary", { hasText: "Dar acceso" }).click(); await menu(p, "Opciones de fernanda@estudio.example"); await btn(p, "Quitar acceso a fernanda@estudio.example"); await p.waitForTimeout(300); } },
  { name: "proyectos-vacio", path: "/projects", do: as("o2"), full: false },
  { name: "proyectos-miembro", path: "/projects", do: as("o3"), full: false },
  { name: "personas", path: "/members" },
  { name: "personas-menu", path: "/members", full: false, do: (p) => menu(p, "Opciones de la invitación a marcela.soto@estudio.example") },
  { name: "personas-quitar", path: "/members", do: async (p) => {
    await failing(p, "**/api/v1/members/**", "LAST_OWNER");
    await btn(p, "Invitar a alguien"); await p.getByText("Qué puede hacer cada rol").click(); await p.getByText("Invitaciones anteriores").click();
    await menu(p, "Opciones de camila@estudio.example"); await btn(p, "Quitar a camila@estudio.example"); await btn(p, "Quitar"); await p.waitForTimeout(300); } },
  { name: "personas-miembro", path: "/members", do: as("o3"), full: false },
  { name: "clasificacion", path: "/classification" },
  { name: "clasificacion-abierta", path: "/classification", do: async (p) => {
    await p.locator("summary", { hasText: "Tus reglas" }).click();
    await menu(p, "Opciones de la regla Orden de compra"); await btn(p, "Editar la regla Orden de compra");
    await btn(p, "Probarla");
    await p.getByLabel("Documento a probar").selectOption("d1");
    await btn(p, "Con la que estás escribiendo"); await p.getByText("Por qué", { exact: true }).click();
    await p.locator("summary", { hasText: "Volver a clasificar" }).click(); await btn(p, "Volver a clasificar");
    await menu(p, "Opciones de la regla Guía de despacho"); await btn(p, "Borrar la regla Guía de despacho");
    await p.waitForTimeout(400); await p.evaluate(() => window.scrollTo(0, 0)); } },
  { name: "clasificacion-vacio", path: "/classification", do: as("o2") },
  { name: "datos", path: "/schemas" },
  { name: "datos-editar", path: "/schemas", do: async (p) => { await btn(p, "Abrir Factura de compra"); await p.waitForTimeout(200); } },
  { name: "datos-detalles", path: "/schemas", do: async (p) => {
    await btn(p, "Abrir Factura de compra");
    await menu(p, "Opciones de Folio"); await btn(p, "Detalles de Folio");
    await menu(p, "Opciones de Forma de pago"); await btn(p, "Opciones y detalles de Forma de pago");
    await p.getByText("Más opciones").click();
    await p.getByText("Probar con un documento").click();
    await p.getByLabel("Documento para probar").selectOption("d1"); await btn(p, "Probar");
    await p.waitForTimeout(400); } },
  { name: "datos-nueva", path: "/schemas", do: async (p) => { await btn(p, "Nueva lista"); await p.getByLabel("Partir de").selectOption("dte_cl"); await p.waitForTimeout(200); } },
  { name: "datos-error", path: "/schemas", do: async (p) => {
    await btn(p, "Nueva lista"); await p.getByLabel("Nombre", { exact: true }).fill("Compras");
    await btn(p, "Agregar dato"); await p.keyboard.type("Número de guía"); await p.getByLabel("Tipo de Número de guía").selectOption("list");
    await btn(p, "Agregar columna"); await btn(p, "Guardar lista"); await p.waitForTimeout(300); } },
  { name: "datos-json", path: "/schemas", only: "pc", do: async (p) => { await btn(p, "Nueva lista"); await p.getByText("Para quien conecta otros sistemas").click(); await btn(p, "Editar el JSON"); } },
  { name: "datos-vacio", path: "/schemas", do: as("o2"), full: false },
  { name: "reglas", path: "/automations" },
  { name: "reglas-probar", path: "/automations", do: async (p) => {
    await menu(p, "Opciones de la regla Facturas grandes"); await btn(p, "Probar la regla Facturas grandes");
    await p.getByLabel("Documento para probar la regla Facturas grandes").selectOption("d2"); await btn(p, "Probar");
    await failing(p, "**/automations/rules/a2*", "FORBIDDEN", 403);
    await p.locator("summary", { hasText: "Filtrar" }).click(); await p.waitForTimeout(300); } },
  { name: "reglas-eliminar", path: "/automations", full: false, do: async (p) => {
    await failing(p, "**/automations/rules/a2*", "FORBIDDEN", 403);
    await menu(p, "Opciones de la regla Lecturas dudosas"); await btn(p, "Eliminar la regla Lecturas dudosas"); await btn(p, "Eliminar"); await p.waitForTimeout(300); } },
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
  { name: "reglas-vacio", path: "/automations", do: as("o2") },
  { name: "reglas-miembro", path: "/automations", do: as("o3"), full: false },
  ...["projects", "members", "schemas", "classification", "automations", "audit"].map((r) => ({ name: `angosto-${r}`, path: `/${r}`, only: "cel", full: false, axe: false, do: async (p) => {
    await p.setViewportSize({ width: 375, height: 812 });
    if (r === "schemas") await btn(p, "Nueva lista");
    if (r === "members") await btn(p, "Invitar a alguien");
    for (const d of await p.locator("main details:not([open]):not(.row-menu) > summary").all()) if (await d.isVisible()) await d.click();
    if (r === "schemas") { await btn(p, "Agregar dato"); await p.locator("fieldset select").last().selectOption("list"); await btn(p, "Agregar columna"); await p.getByRole("button", { name: "Agregar columna" }).scrollIntoViewIfNeeded(); }
  } })),
  { name: "registro", path: "/audit" },
  { name: "registro-codigos", path: "/audit", full: false, do: async (p) => { await menu(p, "Opciones del registro"); await btn(p, "Mostrar los códigos"); } },
  { name: "registro-lecturas", path: "/audit", full: false, do: async (p) => { await btn(p, "Lectura de documentos"); } },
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

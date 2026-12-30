// Los fixtures corren en el mismo proceso que las capturas: el estado se elige con globalThis y se recarga.
const vacio = async (p) => { globalThis.__vacio = true; await p.reload({ waitUntil: "networkidle" }); await p.waitForTimeout(400); globalThis.__vacio = false; };
const pregunta = (modo, nombre) => async (p) => {
  globalThis.__modo = modo;
  await p.getByLabel("Pregunta sobre tus documentos").fill("¿Con cuánto tiempo hay que avisar para no renovar?");
  if (modo) {
    await p.getByRole("radio", { name: nombre }).check();
    await p.getByLabel("Dónde buscar").selectOption("documents");
    for (const d of ["arriendo-local-irarrazaval.pdf", "poliza-incendio-bodega.pdf"]) await p.getByLabel(d).check();
  }
  await p.getByRole("button", { name: "Consultar documentos" }).click();
  await p.waitForTimeout(500);
};
const angosto = async (p) => { await p.setViewportSize({ width: 375, height: 812 }); await p.waitForTimeout(300); };
const falla = async (p) => { globalThis.__falla = true; await p.reload({ waitUntil: "networkidle" }); await p.waitForTimeout(400); globalThis.__falla = false; };
export const pages = [
  ...["/dashboard", "/review", "/assistant", "/ask", "/conversations"].map((path) => ({ name: `angosto${path.replace("/", "-")}`, path, only: "cel", full: false, axe: false, do: angosto })),
  { name: "inicio-lector", path: "/dashboard", do: falla },
  { name: "inicio", path: "/dashboard" },
  { name: "inicio-vacio", path: "/dashboard", do: vacio },
  { name: "revisar", path: "/review" },
  { name: "revisar-vacio", path: "/review", do: vacio },
  { name: "preguntar", path: "/assistant" },
  { name: "preguntar-vacio", path: "/assistant", do: vacio },
  { name: "preguntar-opciones", path: "/assistant", do: async (p) => { await p.getByText("Conversaciones anteriores").click(); await p.getByText("Buscar en").first().click(); } },
  { name: "preguntar-plan", path: "/assistant", do: async (p) => { await p.getByText("Dar una orden hablando").click(); await p.getByText("Pedir un trabajo de varios pasos").click(); await p.getByRole("button", { name: /Suma las facturas/ }).click(); await p.waitForTimeout(400); await p.evaluate(() => window.scrollTo(0, document.body.scrollHeight)); } },
  { name: "consulta", path: "/ask", do: pregunta() },
  { name: "consulta-comparar", path: "/ask", do: pregunta("compare", "Comparar") },
  { name: "consulta-contradicen", path: "/ask", do: pregunta("contradictions", "Ver si se contradicen") },
  { name: "consulta-obligaciones", path: "/ask", do: pregunta("obligations", "Sacar las obligaciones") },
  { name: "conversaciones", path: "/conversations" },
  { name: "inicio-abierto", path: "/dashboard", do: async (p) => { for (const t of [/^Últimas preguntas/, /^Actividad/, /^Plan /]) await p.locator("summary").filter({ hasText: t }).click(); } },
  { name: "preguntar-cita", path: "/assistant", do: async (p) => { await p.getByRole("button", { name: /^Ver más/ }).first().click(); } },
  { name: "consulta-inicial", path: "/ask" },
  { name: "conversaciones-menu", path: "/conversations", full: false, do: async (p) => { await p.getByLabel(/^Opciones de la conversación/).nth(2).click(); } },
  { name: "conversaciones-borrar", path: "/conversations", do: async (p) => { await p.getByLabel(/^Opciones de la conversación/).nth(1).click(); await p.getByRole("button", { name: /^Borrar la conversación/ }).click(); console.log("FOCO", await p.evaluate(() => document.activeElement?.textContent)); await p.getByRole("button", { name: "Borrar", exact: true }).click(); await p.waitForTimeout(300); } },
  { name: "conversaciones-vacio", path: "/conversations", do: vacio },
];

// Cuenta las palabras a la vista en la hoja: todas, y las de la interfaz (sin lo que viene de los documentos).
const palabras = (p) => p.evaluate(() => {
  const root = document.querySelector("main") ?? document.body;
  const papel = "blockquote,.assistant-text,.assistant-question,.printed,.tabular,.dashboard-name,.review-name,.assistant-source-link,.assistant-doc-picks span,.ask-picks span,.dashboard-questions li > :first-child,.assistant-plan-recent button,.ask-duties li > p,.ask-duties h3,.ask-columns h3,.ask-columns article > p,td,textarea";
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let todas = 0, interfaz = 0;
  while (walk.nextNode()) {
    const el = walk.currentNode.parentElement;
    if (!el || el.closest(".sr-only,option,script,style") || !el.checkVisibility({ contentVisibilityAuto: true })) continue;
    const n = (walk.currentNode.nodeValue.match(/[\p{L}\p{N}][^\s]*/gu) ?? []).length;
    todas += n; if (!el.closest(papel)) interfaz += n;
  }
  return { todas, interfaz };
});
for (const page of pages) {
  if (page.name.startsWith("angosto")) continue;
  const before = page.do;
  page.do = async (p, size) => { if (before) await before(p, size); if (size === "pc") console.log("PALABRAS", page.name, JSON.stringify(await palabras(p))); };
}

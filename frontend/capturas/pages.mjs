const vacia = async (p) => { await p.evaluate(() => sessionStorage.setItem("docmind_active_org", "vacia")); await p.reload({ waitUntil: "networkidle" }); };
const comparar = async (p) => { await p.getByLabel("arriendo-local-2025.pdf").check(); await p.getByLabel("arriendo-local-2026-borrador.pdf").check(); await p.getByRole("button", { name: "Comparar", exact: true }).click(); await p.getByRole("heading", { name: "2 documentos comparados" }).waitFor(); };
const list = [
  { name: "comparar", path: "/intelligence", full: false, do: async (p) => { await p.getByLabel("arriendo-local-2025.pdf").check(); } },
  { name: "comparar-resultado", path: "/intelligence", do: comparar },
  { name: "comparar-resumen", path: "/intelligence", only: "cel", do: async (p) => { await comparar(p); await p.getByText("2 datos que coinciden").click(); await p.getByText("1 cambio menor").click(); await p.getByText("Cómo se decide").click(); await p.getByText("Resumir un proyecto completo").click(); await p.getByRole("button", { name: "Resumir proyecto" }).click(); await p.locator("pre").waitFor(); } },
  { name: "comparar-vacio", path: "/intelligence", full: false, do: vacia },
  { name: "riesgos", path: "/risks", do: async (p) => { await p.getByRole("button", { name: "Buscar riesgos" }).click(); await p.getByRole("heading", { name: /cláusulas para mirar/ }).waitFor(); } },
  { name: "riesgos-opciones", path: "/risks", do: async (p) => { await p.getByText("Qué cláusulas buscar").click(); await p.getByRole("combobox", { name: /^Contrato/ }).selectOption("c7"); await p.getByRole("button", { name: "Buscar riesgos" }).click(); await p.getByText("Eso no garantiza").waitFor(); } },
  { name: "riesgos-abierto", path: "/risks", do: async (p) => { await p.getByRole("button", { name: "Buscar riesgos" }).click(); await p.getByText("Qué hacer").first().click(); await p.getByText("Severidad baja").click(); } },
  { name: "riesgos-vacio", path: "/risks", full: false, do: vacia },
  { name: "juridico", path: "/legal" },
  { name: "juridico-abierto", path: "/legal", do: async (p) => { await p.getByRole("button", { name: "Ver las citas" }).click(); await p.getByText("dentro del término de 15 días").first().click(); await p.getByText("dentro de tercero día").first().click(); } },
  { name: "juridico-sin-plazos", path: "/legal", do: async (p) => { await p.getByRole("combobox", { name: /^Expediente/ }).selectOption("p3"); await p.getByText("No encontramos plazos").waitFor(); await p.getByText("Filtrar por vencimiento").click(); } },
  { name: "juridico-vacio", path: "/legal", full: false, do: vacia },
  { name: "tiempo", path: "/timeline" },
  { name: "tiempo-filtros", path: "/timeline", full: false, do: async (p) => { await p.locator("summary", { hasText: "Filtrar" }).click(); await p.locator("summary", { hasText: "Emisión" }).click(); await p.locator("summary", { hasText: "Inicio" }).click(); } },
  { name: "tiempo-vacio", path: "/timeline", full: false, do: vacia },
  { name: "aprobaciones", path: "/approvals" },
  { name: "aprobaciones-hoja", path: "/approvals", do: async (p) => { await p.getByRole("button", { name: "Revisar arriendo" }).click(); await p.getByText("Te toca a ti").waitFor(); } },
  { name: "aprobaciones-dada", path: "/approvals", full: false, do: async (p) => { await p.getByRole("button", { name: "Revisar arriendo" }).click(); await p.getByRole("button", { name: "Dar mi visto bueno" }).click(); await p.getByText("Diste tu visto bueno").waitFor(); await p.waitForTimeout(700); } },
  { name: "aprobaciones-todas", path: "/approvals", do: async (p) => { await p.getByRole("button", { name: "Todas", exact: true }).click(); await p.getByRole("button", { name: "Ver poliza" }).click(); await p.getByText("Rechazada el").waitFor(); await p.getByText("Quién aprueba qué").click(); await p.getByText("Crear un flujo").click(); await p.getByLabel("Quién decide").selectOption("people"); await p.getByRole("button", { name: "Agregar etapa" }).click(); } },
  { name: "aprobaciones-flujos", path: "/approvals", do: async (p) => { await p.getByText("Pedir una aprobación").click(); await p.getByText("Quién aprueba qué").click(); await p.getByLabel("Opciones de Contratos de arriendo").click(); } },
  { name: "aprobaciones-vacio", path: "/approvals", do: vacia },
];

// Palabras de interfaz a la vista en la hoja: sin contar lo impreso de los documentos, los valores ni los nombres de archivo.
const words = (p) => p.evaluate(() => {
  const skip = ".printed, .tabular, q, blockquote > p, .citation-quote, .intelligence-text, .legal-value, .legal-phrase, .intelligence-summary, select, .intelligence-docs, .sr-only, .approvals-comment";
  const walk = document.createTreeWalker(document.querySelector("main"), NodeFilter.SHOW_TEXT);
  let n = 0;
  while (walk.nextNode()) {
    const el = walk.currentNode.parentElement;
    if (!el || el.closest(skip) || !el.checkVisibility()) continue;
    n += walk.currentNode.data.split(/\s+/).filter((w) => /\p{L}/u.test(w) && !/\.(pdf|docx)|@/.test(w)).length;
  }
  return n;
});
export const pages = list.map((it) => ({ ...it, do: async (p, size) => { if (it.do) await it.do(p, size); if (size === "pc" || it.only) console.log("PALABRAS", it.name, await words(p)); } }));

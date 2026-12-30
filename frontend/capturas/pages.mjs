const vacia = async (p) => { await p.evaluate(() => sessionStorage.setItem("docmind_active_org", "vacia")); await p.reload({ waitUntil: "networkidle" }); };
const comparar = async (p) => { await p.getByLabel("arriendo-local-2025.pdf").check(); await p.getByLabel("arriendo-local-2026-borrador.pdf").check(); await p.getByRole("button", { name: "Comparar", exact: true }).click(); await p.getByRole("heading", { name: "2 documentos comparados" }).waitFor(); };
export const pages = [
  { name: "comparar", path: "/intelligence", full: false, do: async (p) => { await p.getByLabel("arriendo-local-2025.pdf").check(); } },
  { name: "comparar-resultado", path: "/intelligence", do: comparar },
  { name: "comparar-resumen", path: "/intelligence", only: "cel", do: async (p) => { await comparar(p); await p.getByText("Ver los 2 datos").click(); await p.getByText("Cómo se decide").click(); await p.getByText("Resumir un proyecto completo").click(); await p.getByRole("button", { name: "Resumir proyecto" }).click(); await p.locator("pre").waitFor(); } },
  { name: "comparar-vacio", path: "/intelligence", full: false, do: vacia },
  { name: "riesgos", path: "/risks", do: async (p) => { await p.getByRole("button", { name: "Buscar riesgos" }).click(); await p.getByRole("heading", { name: /cláusulas para mirar/ }).waitFor(); } },
  { name: "riesgos-opciones", path: "/risks", do: async (p) => { await p.getByText("Qué cláusulas buscar").click(); await p.getByRole("combobox", { name: /^Contrato/ }).selectOption("c7"); await p.getByRole("button", { name: "Buscar riesgos" }).click(); await p.getByText("No encontramos").waitFor(); } },
  { name: "riesgos-vacio", path: "/risks", full: false, do: vacia },
  { name: "juridico", path: "/legal", do: async (p) => { await p.getByText("2 citas más").click(); } },
  { name: "juridico-sin-plazos", path: "/legal", do: async (p) => { await p.getByRole("combobox", { name: /^Expediente/ }).selectOption("p3"); await p.getByText("No encontramos plazos").waitFor(); await p.getByText("Ver solo los que vencen").click(); } },
  { name: "juridico-vacio", path: "/legal", full: false, do: vacia },
  { name: "tiempo", path: "/timeline" },
  { name: "tiempo-filtros", path: "/timeline", full: false, do: async (p) => { await p.getByText("Por tipo de documento o entre").click(); } },
  { name: "tiempo-vacio", path: "/timeline", full: false, do: vacia },
  { name: "aprobaciones", path: "/approvals" },
  { name: "aprobaciones-hoja", path: "/approvals", do: async (p) => { await p.getByRole("button", { name: "Revisar arriendo" }).click(); await p.getByText("Te toca a ti").waitFor(); } },
  { name: "aprobaciones-dada", path: "/approvals", full: false, do: async (p) => { await p.getByRole("button", { name: "Revisar arriendo" }).click(); await p.getByRole("button", { name: "Dar mi visto bueno" }).click(); await p.getByText("Diste tu visto bueno").waitFor(); await p.waitForTimeout(700); } },
  { name: "aprobaciones-todas", path: "/approvals", do: async (p) => { await p.getByRole("button", { name: "Todas las solicitudes" }).click(); await p.getByRole("button", { name: "Ver poliza" }).click(); await p.getByText("Rechazada el").waitFor(); await p.getByText("Crear un flujo").click(); await p.getByLabel("Quién decide").selectOption("people"); await p.getByRole("button", { name: "Agregar otra etapa" }).click(); } },
  { name: "aprobaciones-vacio", path: "/approvals", do: vacia },
];

export const pages = [
  { name: "portada", path: "/" },
  { name: "portada-folio", path: "/", do: async (p) => { await p.getByRole("button", { name: "1848" }).click(); await p.getByText("¿Se equivoca?").click(); } },
  { name: "documentos", path: "/documents" },
  { name: "documentos-carga", path: "/documents", full: false, do: async (p) => { await p.getByLabel("Seleccionar archivos").setInputFiles([{ name: "factura-201.pdf", mimeType: "application/pdf", buffer: Buffer.alloc(90000) }, { name: "contrato-aseo-2026.docx", mimeType: "application/msword", buffer: Buffer.alloc(40000) }]); await p.getByText("Filtrar").click(); await p.getByLabel(/^Opciones de factura-1846/).click(); await p.getByText("Crear un proyecto").click(); } },
  { name: "documento", path: "/documents/d1" },
  { name: "documento-versiones", path: "/documents/d1", full: false, do: async (p) => { await p.getByRole("button", { name: /^Versiones/ }).click(); } },
  { name: "documento-montos", path: "/documents/d1", full: false, do: async (p) => { await p.getByRole("button", { name: "Montos" }).click(); await p.waitForTimeout(200); } },
  { name: "documento-porcentajes", path: "/documents/d1", full: true, do: async (p) => { await p.getByRole("button", { name: /Ver porcentajes/ }).click(); } },
  { name: "entrar", path: "/login" },
];

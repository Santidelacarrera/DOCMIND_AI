export const pages = [
  { name: "documento", path: "/documents/d1" },
  { name: "documento-sin-datos", path: "/documents/d2" },
  { name: "documento-porcentajes", path: "/documents/d1", do: async (p) => { await p.getByRole("button", { name: /Ver porcentajes/ }).click(); } },
  { name: "documento-etiquetas", path: "/documents/d2", do: async (p) => { await p.getByRole("button", { name: "Etiquetas" }).click(); } },
  { name: "facturacion", path: "/billing", do: async (p) => { await p.getByText("Qué incluyen todos los planes").click(); } },
  { name: "listas", path: "/schemas" },
  { name: "conversaciones", path: "/conversations" },
  { name: "finanzas", path: "/finance" },
];

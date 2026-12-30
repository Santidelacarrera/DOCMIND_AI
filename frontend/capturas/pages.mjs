export const pages = [
  { name: "facturacion", path: "/billing" },
  { name: "facturacion-abierta", path: "/billing", do: async (p) => { await p.getByText("Qué incluyen todos los planes").click(); await p.getByText("Qué más incluye").first().click(); } },
];

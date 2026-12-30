export const pages = [
  { name: "facturacion", path: "/billing" },
  { name: "facturacion-abierta", path: "/billing", do: async (p) => { await p.getByText("Simular un pago").click(); await p.getByText("Claves de API, para").click(); } },
  { name: "registro", path: "/register" },
  { name: "registro-invitacion", path: "/register?token=ejemplo" },
  { name: "invitacion", path: "/invitations/accept?token=ejemplo" },
  { name: "invitacion-codigo", path: "/invitations/accept" },
  { name: "entrar", path: "/login" },
  { name: "ajustes", path: "/settings" },
];

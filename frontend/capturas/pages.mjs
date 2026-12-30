const org = (id) => async (p) => {
  await p.evaluate((v) => sessionStorage.setItem("docmind_active_org", v), id);
  await p.reload({ waitUntil: "networkidle" });
};
const cors = { "access-control-allow-origin": "http://localhost:3000", "access-control-allow-credentials": "true" };
const responde = (p, glob, status, body) =>
  p.route(glob, (r) => (r.request().method() === "OPTIONS" ? r.fallback() : r.fulfill({ status, headers: cors, contentType: "application/json", body: JSON.stringify(body) })));
const todas = [
  { name: "ajustes", path: "/settings" },
  { name: "ajustes-codigo", path: "/settings", do: async (p) => { await p.getByRole("button", { name: "Activar la verificación" }).click(); await p.getByText("La app me pide una dirección").click(); await p.locator("summary", { hasText: "Cambiar contraseña" }).click(); } },
  { name: "ajustes-vacio", path: "/settings", do: async (p) => { await org("o2")(p); await p.locator("summary", { hasText: "Cerrar todas" }).click(); await p.getByRole("button", { name: "Cerrar mis sesiones" }).click(); } },
  { name: "ajustes-lector", path: "/settings", do: org("o3"), only: "pc" },
  { name: "ajustes-abierto", path: "/settings", do: async (p) => { await org("o1")(p); for (const t of ["Cerrar todas", "Cambiar el RUT", "Agregar otra empresa"]) await p.locator("summary", { hasText: t }).click(); await p.locator(".row-menu summary").first().click(); } },
  { name: "ajustes-activada", path: "/settings", only: "cel", do: async (p) => { await responde(p, "**/auth/me", 200, { email: "camila@estudio.example", mfa_enabled: true, csrf_token: "x" }); await p.reload({ waitUntil: "networkidle" }); await p.locator("summary", { hasText: "Desactivar" }).click(); } },
  { name: "conexiones", path: "/webhooks", do: org("o1") },
  { name: "conexiones-abierta", path: "/webhooks", do: async (p) => { await org("o1")(p); await p.getByText("Agregar otra conexión").click(); await p.getByText("Solo de algunos proyectos").click(); await p.getByText("Para quien programa").click(); await p.getByLabel("Opciones de Bodega").click(); } },
  { name: "conexiones-vacio", path: "/webhooks", do: org("o2") },
  { name: "conexiones-clave", path: "/webhooks", do: async (p) => { await org("o1")(p); await p.getByText("Agregar otra conexión").click(); await p.getByLabel("Dirección que recibe el aviso").fill("https://contable.estudio.example/avisos"); await p.getByRole("button", { name: "Crear conexión" }).click(); await p.getByText("Copia ahora").waitFor(); } },
  { name: "conexiones-sin-permiso", path: "/webhooks", full: false, do: async (p) => { await responde(p, "**/api/v1/webhooks?*", 403, { detail: "FORBIDDEN" }); await org("o3")(p); } },
  { name: "pasos-nuevo", path: "/onboarding", do: org("o2") },
  { name: "pasos", path: "/onboarding", do: async (p) => { await org("o1")(p); await p.getByText("Dinos qué papeles te llegan").click(); await p.getByRole("button", { name: "Buscar estos datos" }).click(); await p.getByText("Ya hay 8 documentos").click(); await p.getByLabel("Archivo", { exact: true }).setInputFiles([{ name: "factura-1846-maderas-del-sur.pdf", mimeType: "application/pdf", buffer: Buffer.alloc(184320) }]); }, wait: 1200 },
  { name: "pasos-listo", path: "/onboarding", do: org("o1") },
  { name: "pasos-uno", path: "/onboarding", only: "cel", do: async (p) => { await responde(p, "**/api/v1/documents?*", 200, []); await org("o1")(p); } },
  { name: "entrar", path: "/login" },
  { name: "entrar-codigo", path: "/login", do: async (p) => { await responde(p, "**/auth/login", 401, { detail: "MFA_REQUIRED" }); await responde(p, "**/sso/providers", 200, { oidc_enabled: true }); await p.reload({ waitUntil: "networkidle" }); await p.getByLabel("Correo electrónico").fill("camila@estudio.example"); await p.getByLabel("Contraseña").fill("no-es-una-clave"); await p.getByRole("button", { name: "Entrar al panel" }).click(); await p.getByLabel("Código de la app").waitFor(); } },
  { name: "entrar-error", path: "/login", full: false, only: "cel", do: async (p) => { await responde(p, "**/auth/login", 401, { detail: "INVALID_CREDENTIALS" }); await p.getByLabel("Correo electrónico").fill("camila@estudio.example"); await p.getByLabel("Contraseña").fill("no-es-una-clave"); await p.getByRole("button", { name: "Entrar al panel" }).click(); await p.getByText("incorrectos").waitFor(); } },
  { name: "clave", path: "/forgot-password" },
  { name: "clave-enviada", path: "/forgot-password", do: async (p) => { await p.getByLabel("Correo con que entras").fill("camila@estudio.example"); await p.getByRole("button", { name: "Enviarme un enlace" }).click(); await p.getByText("Revisa tu correo").waitFor(); } },
  { name: "clave-enlace", path: "/forgot-password?token=ejemplo-ejemplo-ejemplo" },
  { name: "clave-codigo", path: "/forgot-password", only: "cel", do: async (p) => { await p.getByRole("button", { name: "El enlace no me abre" }).click(); } },
  { name: "invitacion", path: "/invitations/accept?token=ejemplo-ejemplo-ejemplo" },
  { name: "invitacion-codigo", path: "/invitations/accept", do: async (p) => { await responde(p, "**/api/v1/invitations/accept", 403, { detail: "INVITATION_EMAIL_MISMATCH" }); await p.getByLabel("Código de la invitación").fill("ejemplo-ejemplo"); await p.getByRole("button", { name: "Unirme" }).click(); await p.getByText("otro correo").waitFor(); } },
  { name: "privacidad", path: "/privacy", do: org("o1") },
  { name: "privacidad-abierta", path: "/privacy", do: async (p) => { await org("o1")(p); await p.getByText("Qué trae el archivo").click(); await p.getByText("Ver el resto").click(); await p.getByText("Con qué leyes").click(); await p.getByRole("button", { name: "Descargar mis datos" }).click(); } },
  { name: "privacidad-borrar", path: "/privacy", full: false, do: async (p) => { await org("o1")(p); await p.getByRole("button", { name: "Borrar mi historial" }).click(); } },
  { name: "privacidad-publica", path: "/privacy", do: async (p) => { await responde(p, "**/api/v1/organizations", 401, { detail: "NOT_AUTHENTICATED" }); await p.reload({ waitUntil: "networkidle" }); } },
];
// Palabras visibles de la hoja (sin el menú), para comparar antes y después.
const cuenta = (p) => p.evaluate(() => {
  const root = document.querySelector("main") ?? document.querySelector(".auth-card");
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let n = 0;
  while (w.nextNode()) {
    const el = w.currentNode.parentElement;
    if (el.closest(".sr-only, option:not(:checked)") || !(el.closest("select") ?? el).checkVisibility()) continue;
    n += (w.currentNode.data.match(/[\p{L}\p{N}]\S*/gu) ?? []).length;
  }
  return n;
});
export const pages = todas.map((pg) => ({ ...pg, do: async (p, size) => { await pg.do?.(p, size); await p.waitForTimeout(400); console.log("PALABRAS", pg.name, size, await cuenta(p)); } }));

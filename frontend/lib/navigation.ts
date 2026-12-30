/**
 * The places of the app, in one list: the side tabs, the phone menu and the quick search read it.
 * On the side tabs a `folded` group shows only its name until someone opens it (or is inside it), so
 * the daily ones fit without scrolling. The phone menu shows everything.
 */
export type Place = {
  key: string;
  href: string;
  label: string;
  /** What you do there, in the quick search. */
  hint: string;
};

export const PLACE_GROUPS: Array<{ name: string; folded?: boolean; places: Place[] }> = [
  {
    name: "Día a día",
    places: [
      { key: "dashboard", href: "/dashboard", label: "Inicio", hint: "Lo último que pasó y lo que falta" },
      { key: "documents", href: "/documents", label: "Documentos", hint: "Subir, buscar y abrir" },
      { key: "review", href: "/review", label: "Por revisar", hint: "Datos que no se leyeron bien" },
      { key: "assistant", href: "/assistant", label: "Preguntar", hint: "Respuestas con la página al lado" },
      { key: "approvals", href: "/approvals", label: "Aprobaciones", hint: "Lo que espera un visto bueno" },
      { key: "alerts", href: "/alerts", label: "Alertas", hint: "Avisos sobre tus documentos" },
      { key: "calendar", href: "/calendar", label: "Calendario", hint: "Vencimientos, pagos y plazos" },
    ],
  },
  {
    name: "Números",
    places: [
      { key: "finance", href: "/finance", label: "Finanzas", hint: "Montos por mes y por proveedor" },
      { key: "tax", href: "/tax", label: "Impuestos", hint: "Libro de compras, IVA y RUT" },
      { key: "reports", href: "/reports", label: "Informes", hint: "Resúmenes para descargar" },
    ],
  },
  {
    name: "Contratos y causas",
    folded: true,
    places: [
      { key: "intelligence", href: "/intelligence", label: "Comparar", hint: "Diferencias entre documentos" },
      { key: "risks", href: "/risks", label: "Riesgos", hint: "Cláusulas que conviene mirar" },
      { key: "legal", href: "/legal", label: "Jurídico", hint: "Plazos, tribunal y partes de una causa" },
      { key: "timeline", href: "/timeline", label: "Línea de tiempo", hint: "Un expediente ordenado por fecha" },
    ],
  },
  {
    name: "La oficina",
    folded: true,
    places: [
      { key: "projects", href: "/projects", label: "Proyectos", hint: "Proyectos y expedientes, y quién los abre" },
      { key: "members", href: "/members", label: "Personas", hint: "Miembros, roles e invitaciones" },
      { key: "classification", href: "/classification", label: "Clasificación", hint: "Cómo se ordena lo que llega" },
      { key: "schemas", href: "/schemas", label: "Datos a extraer", hint: "Esquemas de campos por tipo de documento" },
      { key: "automations", href: "/automations", label: "Reglas", hint: "Automatizaciones" },
      { key: "audit", href: "/audit", label: "Registro", hint: "Auditoría: qué se hizo y cuándo" },
    ],
  },
  {
    name: "Cuenta",
    folded: true,
    places: [
      { key: "billing", href: "/billing", label: "Plan y facturación", hint: "Consumo, plan y claves de API" },
      { key: "webhooks", href: "/webhooks", label: "Conexiones", hint: "Webhooks hacia otros sistemas" },
      { key: "privacy", href: "/privacy", label: "Privacidad", hint: "Tus datos y tus derechos" },
      { key: "settings", href: "/settings", label: "Ajustes", hint: "Contraseña, verificación en dos pasos y sesiones" },
    ],
  },
];

/** Places without a tab of their own. */
export const OTHER_PLACES: Place[] = [
  { key: "ask", href: "/ask", label: "Consulta rápida", hint: "Una pregunta suelta, con sus citas" },
  { key: "conversations", href: "/conversations", label: "Conversaciones", hint: "Preguntas anteriores" },
  { key: "onboarding", href: "/onboarding", label: "Primeros pasos", hint: "Dejar listo tu espacio" },
];

export const ALL_PLACES: Place[] = [...PLACE_GROUPS.flatMap((g) => g.places), ...OTHER_PLACES];

/** The four that stay under the thumb on a phone. */
export const PHONE_TABS: Place[] = PLACE_GROUPS[0].places.slice(0, 4);

const fold = (text: string) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

/** Places whose name, description or address contains the text, ignoring accents. */
export function findPlaces(query: string): Place[] {
  const q = fold(query.trim());
  if (!q) return ALL_PLACES.slice(0, 8);
  return ALL_PLACES.filter((p) => fold(`${p.label} ${p.hint} ${p.href}`).includes(q));
}

/** Facturación (/billing): qué puede hacer la persona según la instalación, y los textos de la pantalla. */

export type BillingOptions = {
  /** Desarrollo y pruebas: cambiar de plan sin pagar, con el sandbox. */
  selfService: boolean;
  onlinePayments: boolean;
  /** Pasarelas que se ofrecen en el checkout; vacío si no hay checkout. */
  providers: { id: string; live: boolean }[];
};

export const CONTACT_TO_CONTRACT = "Para contratar o cambiar de plan, escríbenos y lo activamos.";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

/**
 * Lee `GET /billing/providers`. Lo que falte o no se entienda cuenta como "no disponible": ante la duda no se
 * ofrecen botones de prueba ni un pago que no existe.
 */
export function billingOptions(body: unknown): BillingOptions {
  const data = isRecord(body) ? body : {};
  const selfService = data.self_service_plan_changes === true;
  const onlinePayments = data.online_payments_enabled === true;
  const catalog = Array.isArray(data.providers) ? data.providers : [];
  const providers = catalog
    .map((p) => (isRecord(p) && typeof p.provider === "string" ? p.provider : ""))
    .filter((id) => id !== "")
    .map((id) => ({ id, live: onlinePayments && id === data.configured_provider }))
    .filter((p) => selfService || p.live);
  return { selfService, onlinePayments, providers };
}

/** La pasarela elegida si se ofrece; si no, el sandbox (pruebas) o la única configurada. */
export function selectedProvider(options: BillingOptions, chosen: string): string {
  const ids = options.providers.map((p) => p.id);
  if (ids.includes(chosen)) return chosen;
  return ids.includes("sandbox") ? "sandbox" : (ids[0] ?? "");
}

/** Dirección de pago a la que se puede llevar a la persona: solo https. */
export function checkoutRedirect(url: unknown): string | null {
  if (typeof url !== "string") return null;
  try {
    return new URL(url).protocol === "https:" ? url : null;
  } catch {
    return null;
  }
}

const PROVIDER_LABELS: Record<string, string> = {
  manual: "Venta directa",
  stripe: "Stripe",
  mercadopago: "Mercado Pago",
  transbank: "Transbank",
};

export function providerLabel(provider: string): string {
  return PROVIDER_LABELS[provider] ?? provider;
}

/** Si se ofrece cancelar: hay un plan pagado con servicio y todavía no se pidió. */
export function canCancel(sub: { status: string; cancel_at_period_end: boolean; plan: { code: string } }): boolean {
  return sub.plan.code !== "FREE" && !sub.cancel_at_period_end && sub.status !== "canceled";
}

/** Texto del período según el estado de la suscripción; `date` ya viene con formato. */
export function periodText(status: string, cancelAtPeriodEnd: boolean, date: string): string {
  if (status === "canceled") return "La suscripción terminó: se aplican los límites del plan Free.";
  if (cancelAtPeriodEnd) return `Cancelada: el plan sigue activo hasta el ${date}.`;
  return `Período vigente hasta el ${date}.`;
}

/** Mensaje de error de la API en español. */
export function billingErrorMessage(detail: unknown, fallback: string): string {
  const known: Record<string, string> = {
    PLAN_CHANGE_NOT_SELF_SERVICE: `El plan no se cambia desde aquí. ${CONTACT_TO_CONTRACT}`,
    ONLINE_PAYMENTS_DISABLED: `El pago en línea no está disponible. ${CONTACT_TO_CONTRACT}`,
    PAYMENT_PROVIDER_NOT_AVAILABLE: "Ese medio de pago no está disponible.",
    PLAN_NOT_PURCHASABLE_ONLINE: `Ese plan no se contrata en línea. ${CONTACT_TO_CONTRACT}`,
    REFUND_REQUIRES_OPERATOR: "Los reembolsos los gestiona nuestro equipo: escríbenos y lo revisamos.",
    IDEMPOTENCY_KEY_CONFLICT: "Esa solicitud ya corresponde a otro movimiento. Vuelve a intentarlo.",
    PAYMENT_PROVIDER_UNAVAILABLE: "La pasarela de pago no responde. Espera un momento y vuelve a intentarlo.",
    PAYMENT_PROVIDER_REJECTED: "La pasarela de pago rechazó la solicitud.",
    UNSUPPORTED_CURRENCY: "Ese medio de pago no acepta la moneda elegida.",
    FORBIDDEN: "No tienes permisos para esta acción.",
  };
  return (typeof detail === "string" && known[detail]) || fallback;
}

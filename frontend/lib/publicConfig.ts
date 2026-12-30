// Lo que la web necesita saber antes de que alguien inicie sesión (GET /api/v1/public/config), y la lógica
// del registro y de las invitaciones que no depende de React. Sin imports, para probarla con node --test.

export type PublicTerms = { version: string; termsUrl: string; privacyUrl: string };
export type PublicConfig = {
  supportEmail: string | null;
  terms: PublicTerms | null;
  registrationMode: "open" | "invitation";
};

export const PUBLIC_CONFIG_PATH = "/api/v1/public/config";

/** Mientras carga, o si no se pudo leer: nada que mostrar. La API decide igual al recibir el registro. */
export const DEFAULT_PUBLIC_CONFIG: PublicConfig = { supportEmail: null, terms: null, registrationMode: "open" };

function webUrl(value: unknown): string | null {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" || url.protocol === "http:" ? url.toString() : null;
  } catch {
    return null;
  }
}

export function parsePublicConfig(body: unknown): PublicConfig {
  if (!body || typeof body !== "object") return DEFAULT_PUBLIC_CONFIG;
  const raw = body as { support_email?: unknown; terms?: unknown; registration_mode?: unknown };
  const terms = (raw.terms ?? {}) as { version?: unknown; terms_url?: unknown; privacy_url?: unknown };
  const termsUrl = webUrl(terms.terms_url);
  const privacyUrl = webUrl(terms.privacy_url);
  return {
    supportEmail: typeof raw.support_email === "string" && raw.support_email ? raw.support_email : null,
    terms:
      typeof terms.version === "string" && terms.version && termsUrl && privacyUrl
        ? { version: terms.version, termsUrl, privacyUrl }
        : null,
    registrationMode: raw.registration_mode === "invitation" ? "invitation" : "open",
  };
}

export function supportHref(email: string): string {
  return `mailto:${email.split("@").map(encodeURIComponent).join("@")}`;
}

/** Por invitación, sin un token en el enlace no hay nada que completar. */
export function canRegister(config: PublicConfig, invitationToken: string): boolean {
  return config.registrationMode === "open" || invitationToken !== "";
}

export function registrationBody(input: {
  email: string;
  password: string;
  organizationName: string;
  invitationToken: string;
  terms: PublicTerms | null;
}): Record<string, string> {
  return {
    email: input.email.trim(),
    password: input.password,
    ...(input.invitationToken
      ? { invitation_token: input.invitationToken }
      : { organization_name: input.organizationName.trim() }),
    ...(input.terms ? { accepted_terms_version: input.terms.version } : {}),
  };
}

const REGISTER_ERRORS: Record<string, string> = {
  EMAIL_EXISTS: "Ya existe una cuenta registrada con ese correo.",
  TERMS_NOT_ACCEPTED: "Debes aceptar los términos vigentes. Si no ves la casilla, recarga la página.",
  REGISTRATION_BY_INVITATION_ONLY:
    "El registro es solo por invitación. Usa el enlace más reciente que recibiste y el mismo correo al que llegó.",
  PASSWORD_TOO_SIMPLE: "La contraseña es demasiado simple: usa más caracteres distintos.",
  PASSWORD_CONTAINS_EMAIL: "La contraseña no puede contener tu correo.",
  PASSWORD_TOO_COMMON: "Esa contraseña es demasiado común. Elige otra.",
  RATE_LIMITED: "Demasiados intentos. Espera un minuto y vuelve a intentarlo.",
};

const INVITATION_ERRORS: Record<string, string> = {
  INVITATION_NOT_FOUND: "La invitación no existe, ya se usó o fue anulada. Pide una nueva a quien te invitó.",
  INVITATION_EXPIRED: "La invitación venció. Pide una nueva a quien te invitó.",
  INVITATION_EMAIL_MISMATCH: "La invitación es para otro correo. Usa el mismo correo donde la recibiste.",
};

function message(errors: Record<string, string>, detail: unknown, fallback: string): string {
  return typeof detail === "string" && Object.hasOwn(errors, detail) ? errors[detail] : fallback;
}

export function registerErrorMessage(detail: unknown): string {
  return message({ ...REGISTER_ERRORS, ...INVITATION_ERRORS }, detail, "No fue posible completar el registro.");
}

export function acceptErrorMessage(detail: unknown): string {
  return message(INVITATION_ERRORS, detail, "No se pudo aceptar la invitación.");
}

/** Crear la cuenta con la invitación: se entra directo a la organización que invita. */
export function registerWithInvitationPath(token: string): string {
  return `/register?token=${encodeURIComponent(token)}`;
}

/** Iniciar sesión y volver a la misma invitación. */
export function loginForInvitationPath(token: string): string {
  return `/login?next=${encodeURIComponent(`/invitations/accept?token=${encodeURIComponent(token)}`)}`;
}

/** A dónde ir tras iniciar sesión: una ruta de esta misma web, o el panel. */
export function nextPath(next: string | null): string {
  const home = "/dashboard";
  if (!next || !next.startsWith("/")) return home;
  try {
    const base = "http://app.invalid";
    const url = new URL(next, base);
    if (url.origin !== base || url.pathname.startsWith("//")) return home;
    return `${url.pathname}${url.search}${url.hash}`;
  } catch {
    return home;
  }
}

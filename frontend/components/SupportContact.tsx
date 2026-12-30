"use client";

import { supportHref } from "../lib/publicConfig";
import { usePublicConfig } from "../lib/usePublicConfig";

/** Contacto de soporte (SUPPORT_EMAIL). Sin configurar, no ocupa lugar. */
export default function SupportContact() {
  const { config } = usePublicConfig();
  if (!config.supportEmail) return null;
  return (
    <p className="support-contact">
      ¿Necesitas ayuda? Escríbenos a <a href={supportHref(config.supportEmail)}>{config.supportEmail}</a>
    </p>
  );
}

"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useState } from "react";
import Brand from "../../components/Brand";
import SupportContact from "../../components/SupportContact";
import { AlertBanner } from "../../components/ui";
import { api } from "../../lib/api";
import {
  canRegister,
  loginForInvitationPath,
  registerErrorMessage,
  registrationBody,
} from "../../lib/publicConfig";
import { usePublicConfig } from "../../lib/usePublicConfig";
import { setStoredOrgId } from "../../lib/workspace";

function RegisterForm() {
  const router = useRouter();
  const invitationToken = (useSearchParams().get("token") ?? "").trim();
  const { config, ready } = usePublicConfig();
  const [termsAccepted, setTermsAccepted] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [organizationName, setOrganizationName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (password.length < 12) {
      setError("La contraseña debe tener al menos 12 caracteres.");
      return;
    }
    if (config.terms && !termsAccepted) {
      setError(registerErrorMessage("TERMS_NOT_ACCEPTED"));
      return;
    }
    setBusy(true);
    try {
      const res = await api("/api/v1/auth/register", {
        method: "POST",
        body: JSON.stringify(
          registrationBody({ email, password, organizationName, invitationToken, terms: config.terms }),
        ),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
        setError(registerErrorMessage(body.detail));
        return;
      }
      setStoredOrgId("");
      router.push("/dashboard");
    } finally {
      setBusy(false);
    }
  }

  const allowed = canRegister(config, invitationToken);

  return (
    <div className="auth-shell">
      <div className="auth-card">
        <Brand href="/" />
        <h1>Crear cuenta</h1>
        {allowed && invitationToken && <p>Usa el correo al que llegó la invitación.</p>}

        {allowed ? (
          <form onSubmit={submit}>
            {!invitationToken && (
              <label>
                Tu empresa
                <input
                  type="text"
                  value={organizationName}
                  onChange={(e) => setOrganizationName(e.target.value)}
                  placeholder="Ferretería El Roble"
                  required
                />
              </label>
            )}

            <label>
              Correo electrónico
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                autoComplete="email"
                required
              />
            </label>

            <label>
              Contraseña, de 12 caracteres o más
              <input
                type="password"
                minLength={12}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="new-password"
                required
              />
            </label>

            {config.terms && (
              <label className="inline-check">
                <input
                  type="checkbox"
                  checked={termsAccepted}
                  onChange={(e) => setTermsAccepted(e.target.checked)}
                  required
                />
                <span>
                  Acepto los{" "}
                  <a href={config.terms.termsUrl} target="_blank" rel="noopener noreferrer">
                    términos de servicio
                  </a>{" "}
                  y la{" "}
                  <a href={config.terms.privacyUrl} target="_blank" rel="noopener noreferrer">
                    política de privacidad
                  </a>{" "}
                  (versión {config.terms.version}).
                </span>
              </label>
            )}

            {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}

            <button type="submit" disabled={busy || !ready}>
              {busy ? "Creando la cuenta" : "Crear cuenta"}
            </button>
          </form>
        ) : (
          <AlertBanner>
            Solo se entra por invitación. Abre el enlace del correo que te mandaron.
          </AlertBanner>
        )}

        <p>
          <Link href={invitationToken ? loginForInvitationPath(invitationToken) : "/login"} className="back-link">
            Ya tengo cuenta
          </Link>
        </p>
        <SupportContact />
      </div>
    </div>
  );
}

export default function RegisterPage() {
  return (
    <Suspense fallback={<div className="auth-shell"><div className="auth-card"><p>Un momento</p></div></div>}>
      <RegisterForm />
    </Suspense>
  );
}

"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useEffect, useState } from "react";
import Brand from "../../components/Brand";
import { AlertBanner } from "../../components/ui";
import { api, apiHref, DEAD_LINK } from "../../lib/api";
import { setStoredOrgId } from "../../lib/workspace";

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [mfaRequired, setMfaRequired] = useState(false);
  const [oidcEnabled, setOidcEnabled] = useState(false);
  const ssoHref = apiHref("/api/v1/auth/sso/oidc/start");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    void api("/api/v1/auth/sso/providers")
      .then(async (res) => {
        if (res.ok) {
          const data = (await res.json()) as { oidc_enabled?: boolean };
          setOidcEnabled(Boolean(data.oidc_enabled));
        }
      })
      .catch(() => {});
  }, []);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const payload: Record<string, string> = { email: email.trim(), password };
      if (mfaRequired || totpCode.trim()) {
        payload.totp_code = totpCode.trim();
      }
      const res = await api("/api/v1/auth/login", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: string };
        if (body.detail === "MFA_REQUIRED") {
          setMfaRequired(true); // not a mistake: the form asks for the code below
        } else if (body.detail === "INVALID_MFA_CODE") {
          setMfaRequired(true);
          setError("Ese código no sirve. Escribe el que muestra ahora tu app: cambia a cada rato.");
        } else if (res.status === 429) {
          setError("Van muchos intentos seguidos. Espera un minuto y prueba de nuevo.");
        } else {
          setError("Correo o contraseña incorrectos.");
        }
        return;
      }
      setStoredOrgId("");
      const next = params.get("next");
      if (next && next.startsWith("/") && !next.startsWith("//")) {
        router.push(next);
      } else {
        router.push("/dashboard");
      }
    } catch {
      setError("No hay conexión con el servidor. Revisa tu internet y prueba de nuevo.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-shell">
      <div className="auth-card">
        <Brand href="/" />
        <h1>Iniciar sesión</h1>

        <form onSubmit={submit}>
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
            Contraseña
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password"
              required
            />
          </label>

          {mfaRequired && (
            <>
              <p role="status">Falta un paso. Abre tu app de verificación y escribe el código de 6 números.</p>
              <label>
                Código de la app
                <input
                  type="text"
                  inputMode="numeric"
                  value={totpCode}
                  onChange={(e) => setTotpCode(e.target.value)}
                  autoComplete="one-time-code"
                  autoFocus
                  required
                />
              </label>
            </>
          )}

          {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}

          <button type="submit" disabled={busy}>
            {busy ? "Entrando" : "Entrar al panel"}
          </button>

          {oidcEnabled && ssoHref !== DEAD_LINK && (
            <a href={ssoHref} className="btn btn-secondary">
              Entrar con la cuenta de tu empresa
            </a>
          )}
        </form>

        <div>
          <p>
            <Link href="/forgot-password" className="back-link">
              Olvidé mi contraseña
            </Link>
          </p>
          <p>
            ¿Primera vez aquí?{" "}
            <Link href="/register" className="back-link">
              Crea tu cuenta
            </Link>
          </p>
        </div>
      </div>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={<div className="auth-shell"><div className="auth-card"><p>Abriendo</p></div></div>}>
      <LoginForm />
    </Suspense>
  );
}

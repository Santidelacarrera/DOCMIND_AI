"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useEffect, useState } from "react";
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
          setMfaRequired(true);
          setError("Esta cuenta tiene verificación en dos pasos activa. Ingresa tu código TOTP.");
        } else if (body.detail === "INVALID_MFA_CODE") {
          setMfaRequired(true);
          setError("El código MFA ingresado no es válido.");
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
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-shell">
      <div className="auth-card">
        <div className="toolbar" style={{ justifyContent: "space-between" }}>
          <Link href="/" className="brand-mark">
            <span className="brand-seal">D</span>
            <span>DocMind AI</span>
          </Link>
          <span className="badge">Acceso seguro</span>
        </div>

        <div>
          <h1>Iniciar sesión</h1>
          <p style={{ marginTop: 4, fontSize: 13 }}>
            Ingresa con tu cuenta corporativa para acceder a tus documentos.
          </p>
        </div>

        <form onSubmit={submit}>
          <label>
            Correo electrónico
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="nombre@empresa.cl"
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
            <label>
              Código de verificación MFA (6 dígitos)
              <input
                type="text"
                inputMode="numeric"
                value={totpCode}
                onChange={(e) => setTotpCode(e.target.value)}
                placeholder="123456"
                autoComplete="one-time-code"
                required
              />
            </label>
          )}

          {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}

          <button type="submit" disabled={busy}>
            {busy ? "Verificando..." : "Entrar al panel"}
          </button>
        </form>

        {oidcEnabled && ssoHref !== DEAD_LINK && (
          <a
            href={ssoHref}
            className="btn btn-secondary"
            style={{ width: "100%", textAlign: "center" }}
          >
            Continuar con SSO corporativo (OIDC)
          </a>
        )}

        <div className="toolbar" style={{ justifyContent: "space-between", fontSize: 13 }}>
          <Link href="/forgot-password" style={{ color: "var(--accent)", fontWeight: 500 }}>
            ¿Olvidaste tu contraseña?
          </Link>
          <Link href="/register" style={{ color: "var(--accent)", fontWeight: 500 }}>
            Crear cuenta
          </Link>
        </div>
      </div>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={<div className="auth-shell"><div className="auth-card"><p>Cargando...</p></div></div>}>
      <LoginForm />
    </Suspense>
  );
}

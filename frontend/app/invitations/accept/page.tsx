"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useState } from "react";
import SupportContact from "../../../components/SupportContact";
import { AlertBanner } from "../../../components/ui";
import { api } from "../../../lib/api";
import { acceptErrorMessage, loginForInvitationPath, registerWithInvitationPath } from "../../../lib/publicConfig";
import { setStoredOrgId } from "../../../lib/workspace";

function AcceptInvitationInner() {
  const router = useRouter();
  const params = useSearchParams();
  const [token, setToken] = useState(params.get("token") ?? "");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const invitationToken = token.trim();

  async function accept(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setMessage(null);
    setBusy(true);
    try {
      const res = await api("/api/v1/invitations/accept", {
        method: "POST",
        body: JSON.stringify({ token: invitationToken }),
      });
      if (res.status === 401) {
        setError("Primero crea tu cuenta o inicia sesión con el correo donde recibiste la invitación.");
        return;
      }
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
        setError(acceptErrorMessage(body.detail));
        return;
      }
      const data = (await res.json()) as { organization_id?: string };
      if (data.organization_id) setStoredOrgId(data.organization_id);
      setMessage("Invitación aceptada. Redirigiendo a tu organización...");
      setTimeout(() => router.push("/dashboard"), 700);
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
          <span className="badge">Invitación</span>
        </div>

        <div>
          <h1>Aceptar invitación</h1>
          <p style={{ marginTop: 4, fontSize: 13 }}>
            Si aún no tienes cuenta, créala con el correo donde recibiste la invitación y entrarás directo a la
            organización. Si ya tienes una, inicia sesión y acéptala aquí.
          </p>
        </div>

        {invitationToken && (
          <div className="toolbar">
            <Link href={registerWithInvitationPath(invitationToken)} className="btn">
              Crear mi cuenta
            </Link>
            <Link href={loginForInvitationPath(invitationToken)} className="btn btn-secondary">
              Ya tengo cuenta
            </Link>
          </div>
        )}

        <form onSubmit={accept}>
          <label>
            Token de invitación
            <input
              type="text"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder="Token recibido por correo"
              required
            />
          </label>
          <button type="submit" disabled={busy || !invitationToken}>
            {busy ? "Validando..." : "Unirme a la organización"}
          </button>
        </form>

        {message && <AlertBanner tone="ok">{message}</AlertBanner>}
        {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}

        <div className="toolbar" style={{ justifyContent: "space-between", fontSize: 13 }}>
          <Link href="/login" style={{ color: "var(--accent)", fontWeight: 500 }}>
            Iniciar sesión
          </Link>
          <Link href="/dashboard" style={{ color: "var(--accent)", fontWeight: 500 }}>
            Ir al panel
          </Link>
        </div>
        <SupportContact />
      </div>
    </div>
  );
}

export default function AcceptInvitationPage() {
  return (
    <Suspense fallback={<div className="auth-shell"><div className="auth-card"><p>Cargando invitación...</p></div></div>}>
      <AcceptInvitationInner />
    </Suspense>
  );
}

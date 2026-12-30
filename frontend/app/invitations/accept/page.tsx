"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useState } from "react";
import Brand from "../../../components/Brand";
import SupportContact from "../../../components/SupportContact";
import { AlertBanner } from "../../../components/ui";
import { api } from "../../../lib/api";
import { APP_NAME } from "../../../lib/brand";
import { acceptErrorMessage, loginForInvitationPath, registerWithInvitationPath } from "../../../lib/publicConfig";
import { setStoredOrgId } from "../../../lib/workspace";

function AcceptInvitationInner() {
  const router = useRouter();
  const params = useSearchParams();
  const initialToken = params.get("token") ?? "";
  const [token, setToken] = useState(initialToken);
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
      setMessage("Listo, ya eres parte del equipo. Te llevamos al panel.");
      setTimeout(() => router.push("/dashboard"), 700);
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
        <h1>Te invitaron a trabajar en {APP_NAME}</h1>
        <p>Usa el correo al que llegó la invitación.</p>

        {initialToken && (
          <>
            <Link href={registerWithInvitationPath(invitationToken)} className="btn">
              Crear mi cuenta
            </Link>
            <Link href={loginForInvitationPath(invitationToken)} className="btn btn-secondary">
              Ya tengo cuenta
            </Link>
          </>
        )}

        <form onSubmit={accept}>
          {!initialToken && (
            <label>
              Código de la invitación
              <input type="text" value={token} onChange={(e) => setToken(e.target.value)} required />
              <span className="quiet">
                Viene después de <code>token=</code> en el enlace.
              </span>
            </label>
          )}
          {message && <AlertBanner tone="ok">{message}</AlertBanner>}
          {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
          <button type="submit" className={initialToken ? "btn-ghost" : undefined} disabled={busy || !invitationToken}>
            {busy ? "Un momento" : initialToken ? "Ya inicié sesión, unirme" : "Unirme al equipo"}
          </button>
        </form>

        {!initialToken && (
          <p>
            <Link href="/login" className="back-link">
              Iniciar sesión
            </Link>
          </p>
        )}
        <SupportContact />
      </div>
    </div>
  );
}

export default function AcceptInvitationPage() {
  return (
    <Suspense fallback={<div className="auth-shell"><div className="auth-card"><p>Abriendo la invitación</p></div></div>}>
      <AcceptInvitationInner />
    </Suspense>
  );
}

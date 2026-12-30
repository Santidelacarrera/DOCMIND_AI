"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useState } from "react";
import Brand from "../../../components/Brand";
import { AlertBanner } from "../../../components/ui";
import { api } from "../../../lib/api";
import { APP_NAME } from "../../../lib/brand";
import { setStoredOrgId } from "../../../lib/workspace";

const INVITATION_ERRORS: Record<string, string> = {
  INVITATION_NOT_FOUND: "Esta invitación ya se usó, se anuló o está mal copiada. Pide que te manden otra.",
  INVITATION_EXPIRED: "La invitación se venció. Pide que te manden otra.",
  INVITATION_EMAIL_MISMATCH: "La invitación llegó a otro correo. Entra con la cuenta de ese correo y vuelve a abrir el enlace.",
};

function AcceptInvitationInner() {
  const router = useRouter();
  const params = useSearchParams();
  const initialToken = params.get("token") ?? "";
  const [token, setToken] = useState(initialToken);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function accept(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setMessage(null);
    setBusy(true);
    try {
      const res = await api(`/api/v1/invitations/accept?token=${encodeURIComponent(token.trim())}`, {
        method: "POST",
      });
      if (res.status === 401) {
        setError("Primero inicia sesión con el correo al que llegó la invitación. Después vuelve a abrir el enlace.");
        return;
      }
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
        setError(
          INVITATION_ERRORS[String(body.detail)] ??
            "No pudimos aceptar la invitación. Prueba de nuevo; si sigue igual, pide que te manden otra.",
        );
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
        <p>Para unirte, entra primero con el mismo correo al que llegó la invitación.</p>

        <form onSubmit={accept}>
          {!initialToken && (
            <label>
              Código de la invitación
              <input type="text" value={token} onChange={(e) => setToken(e.target.value)} required />
              <span className="quiet">
                Es lo que viene después de <code>token=</code> en el enlace que te llegó.
              </span>
            </label>
          )}
          {message && <AlertBanner tone="ok">{message}</AlertBanner>}
          {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
          <button type="submit" disabled={busy || !token.trim()}>
            {busy ? "Un momento" : "Unirme al equipo"}
          </button>
        </form>

        <div>
          <p>
            ¿Ya tienes cuenta?{" "}
            <Link href="/login" className="back-link">
              Inicia sesión
            </Link>
          </p>
          <p>
            ¿Todavía no?{" "}
            <Link href="/register" className="back-link">
              Créala con ese correo
            </Link>
          </p>
          <p>
            <Link href="/dashboard" className="back-link">
              Ir al panel
            </Link>
          </p>
        </div>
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

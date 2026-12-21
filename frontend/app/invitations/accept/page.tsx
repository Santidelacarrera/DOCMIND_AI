"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useState } from "react";
import { AlertBanner } from "../../../components/ui";
import { api } from "../../../lib/api";
import { setStoredOrgId } from "../../../lib/workspace";

function AcceptInvitationInner() {
  const router = useRouter();
  const params = useSearchParams();
  const [token, setToken] = useState(params.get("token") ?? "");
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
        setError("Debes iniciar sesión con el correo invitado antes de aceptar la invitación.");
        return;
      }
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: string };
        setError(body.detail || "No se pudo aceptar la invitación.");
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
            Únete a una organización existente ingresando el token de invitación mientras tienes sesión activa.
          </p>
        </div>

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
          <button type="submit" disabled={busy || !token.trim()}>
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

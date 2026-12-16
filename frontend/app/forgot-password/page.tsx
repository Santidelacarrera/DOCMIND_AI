"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useState } from "react";
import { AlertBanner } from "../../components/ui";
import { api } from "../../lib/api";

function ForgotPasswordForm() {
  const params = useSearchParams();
  const initialToken = params.get("token") ?? "";
  const [mode, setMode] = useState<"request" | "confirm">(initialToken ? "confirm" : "request");
  const [email, setEmail] = useState("");
  const [token, setToken] = useState(initialToken);
  const [newPassword, setNewPassword] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function requestReset(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setMessage(null);
    setBusy(true);
    try {
      const res = await api("/api/v1/auth/password-reset/request", {
        method: "POST",
        body: JSON.stringify({ email: email.trim() }),
      });
      if (!res.ok) {
        setError("No se pudo procesar la solicitud de recuperación.");
        return;
      }
      setMessage(
        "Si el correo está registrado, enviamos un enlace temporal válido por 30 minutos.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function confirmReset(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setMessage(null);
    if (newPassword.length < 12) {
      setError("La nueva contraseña debe tener al menos 12 caracteres.");
      return;
    }
    setBusy(true);
    try {
      const res = await api("/api/v1/auth/password-reset/confirm", {
        method: "POST",
        body: JSON.stringify({ token: token.trim(), new_password: newPassword }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: string };
        setError(body.detail || "El token de recuperación es inválido o expiró.");
        return;
      }
      setMessage("Contraseña actualizada correctamente. Ya puedes iniciar sesión con tu nueva clave.");
      setNewPassword("");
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
          <span className="badge">Recuperación</span>
        </div>

        <div>
          <h1>Recuperar contraseña</h1>
          <p style={{ marginTop: 4, fontSize: 13 }}>
            Solicita un enlace temporal o ingresa el token recibido para establecer una nueva contraseña.
          </p>
        </div>

        <div className="tabs" style={{ padding: "0 0 8px" }}>
          <button
            type="button"
            className={mode === "request" ? "active" : ""}
            onClick={() => setMode("request")}
          >
            Solicitar enlace
          </button>
          <button
            type="button"
            className={mode === "confirm" ? "active" : ""}
            onClick={() => setMode("confirm")}
          >
            Tengo un token
          </button>
        </div>

        {mode === "request" ? (
          <form onSubmit={requestReset}>
            <label>
              Correo electrónico registrado
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="nombre@empresa.cl"
                required
              />
            </label>
            <button type="submit" disabled={busy}>
              {busy ? "Enviando..." : "Enviar instrucciones"}
            </button>
          </form>
        ) : (
          <form onSubmit={confirmReset}>
            <label>
              Token de recuperación
              <input
                type="text"
                value={token}
                onChange={(e) => setToken(e.target.value)}
                placeholder="Pega aquí el token recibido"
                required
              />
            </label>
            <label>
              Nueva contraseña (mínimo 12 caracteres)
              <input
                type="password"
                minLength={12}
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                required
              />
            </label>
            <button type="submit" disabled={busy}>
              {busy ? "Guardando..." : "Restablecer contraseña"}
            </button>
          </form>
        )}

        {message && <AlertBanner tone="ok">{message}</AlertBanner>}
        {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}

        <Link href="/login" style={{ color: "var(--accent)", fontSize: 13, fontWeight: 500 }}>
          Volver a iniciar sesión
        </Link>
      </div>
    </div>
  );
}

export default function ForgotPasswordPage() {
  return (
    <Suspense fallback={<div className="auth-shell"><div className="auth-card"><p>Cargando...</p></div></div>}>
      <ForgotPasswordForm />
    </Suspense>
  );
}

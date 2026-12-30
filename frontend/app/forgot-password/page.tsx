"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useState } from "react";
import Brand from "../../components/Brand";
import { AlertBanner } from "../../components/ui";
import { api } from "../../lib/api";
import "./forgot-password.css";

const RESET_ERRORS: Record<string, string> = {
  INVALID_OR_EXPIRED_RESET_TOKEN: "Este enlace ya se usó o se venció. Pide otro y usa el más nuevo.",
  PASSWORD_TOO_SIMPLE: "Esa contraseña repite muy pocas letras. Mézclalas un poco más.",
  PASSWORD_CONTAINS_EMAIL: "La contraseña no puede llevar tu nombre de correo.",
  PASSWORD_TOO_COMMON: "Esa contraseña es de las primeras que alguien probaría. Elige otra.",
};
const TOO_MANY = "Van muchos intentos seguidos. Espera un minuto y prueba de nuevo.";
const NO_CONNECTION = "No hay conexión con el servidor. Revisa tu internet y prueba de nuevo.";

function ForgotPasswordForm() {
  const params = useSearchParams();
  const initialToken = params.get("token") ?? "";
  const [mode, setMode] = useState<"request" | "confirm">(initialToken ? "confirm" : "request");
  const [email, setEmail] = useState("");
  const [token, setToken] = useState(initialToken);
  // Whoever arrived from the link in the mail has no code to copy.
  const [fromLink, setFromLink] = useState(Boolean(initialToken));
  const [newPassword, setNewPassword] = useState("");
  const [done, setDone] = useState<"sent" | "changed" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function go(to: "request" | "confirm") {
    setMode(to);
    setFromLink(false);
    setToken("");
    setDone(null);
    setError(null);
  }

  async function requestReset(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const res = await api("/api/v1/auth/password-reset/request", {
        method: "POST",
        body: JSON.stringify({ email: email.trim() }),
      });
      if (!res.ok) {
        setError(
          res.status === 429
            ? TOO_MANY
            : "No pudimos pedir el enlace. Prueba de nuevo en un momento.",
        );
        return;
      }
      setDone("sent");
    } catch {
      setError(NO_CONNECTION);
    } finally {
      setBusy(false);
    }
  }

  async function confirmReset(e: FormEvent) {
    e.preventDefault();
    setError(null);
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
        const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
        setError(
          res.status === 429
            ? TOO_MANY
            : (RESET_ERRORS[String(body.detail)] ?? RESET_ERRORS.INVALID_OR_EXPIRED_RESET_TOKEN),
        );
        return;
      }
      setDone("changed");
      setNewPassword("");
    } catch {
      setError(NO_CONNECTION);
    } finally {
      setBusy(false);
    }
  }

  if (done === "changed") {
    return (
      <div role="status" className="auth-card">
        <Brand href="/" />
        <h1>Tu contraseña ya cambió</h1>
        <p>Las sesiones que tenías abiertas se cerraron. Entra de nuevo con la contraseña nueva.</p>
        <Link href="/login" className="btn">
          Iniciar sesión
        </Link>
      </div>
    );
  }

  if (done === "sent") {
    return (
      <div role="status" className="auth-card">
        <Brand href="/" />
        <h1>Revisa tu correo</h1>
        <p>
          Si <strong className="printed">{email.trim()}</strong> tiene una cuenta, le enviamos un enlace que sirve por
          30 minutos.
        </p>
        <p>¿No aparece? Mira en el correo no deseado.</p>
        <button type="button" className="btn-secondary" onClick={() => go("request")}>
          Pedirlo de nuevo
        </button>
        <p>
          <Link href="/login" className="back-link">
            Volver a iniciar sesión
          </Link>
        </p>
      </div>
    );
  }

  return (
    <div className="auth-card">
      <Brand href="/" />

      {mode === "request" ? (
        <>
          <h1>Recuperar contraseña</h1>
          <p>Escribe tu correo y te mandamos un enlace para poner una nueva.</p>
          <form onSubmit={requestReset}>
            <label>
              El correo con que entras
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                autoComplete="email"
                required
              />
            </label>
            {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
            <button type="submit" disabled={busy}>
              {busy ? "Enviando" : "Enviar enlace"}
            </button>
          </form>
        </>
      ) : (
        <>
          <h1>Elige una contraseña nueva</h1>
          <form onSubmit={confirmReset}>
            {!fromLink && (
              <label>
                Código del correo
                <input type="text" value={token} onChange={(e) => setToken(e.target.value)} required />
                <span className="quiet">
                  Es lo que viene después de <code>token=</code> en el enlace que te llegó.
                </span>
              </label>
            )}
            <label>
              Contraseña nueva, de 12 caracteres o más
              <input
                type="password"
                minLength={12}
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                autoComplete="new-password"
                required
              />
            </label>
            {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
            <button type="submit" disabled={busy}>
              {busy ? "Guardando" : "Guardar contraseña"}
            </button>
          </form>
        </>
      )}

      <div>
        <p>
          <button type="button" className="forgot-password-switch" onClick={() => go(mode === "request" ? "confirm" : "request")}>
            {mode === "request" ? "Tengo el correo, pero el enlace no abre" : "Pedir otro enlace"}
          </button>
        </p>
        <p>
          <Link href="/login" className="back-link">
            Volver a iniciar sesión
          </Link>
        </p>
      </div>
    </div>
  );
}

export default function ForgotPasswordPage() {
  return (
    <div className="auth-shell">
      <Suspense fallback={<div className="auth-card"><p>Abriendo</p></div>}>
        <ForgotPasswordForm />
      </Suspense>
    </div>
  );
}

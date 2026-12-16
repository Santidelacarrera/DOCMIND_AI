"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { FormEvent, useState } from "react";
import { AlertBanner } from "../../components/ui";
import { api } from "../../lib/api";
import { setStoredOrgId } from "../../lib/workspace";

export default function RegisterPage() {
  const router = useRouter();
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
    setBusy(true);
    try {
      const res = await api("/api/v1/auth/register", {
        method: "POST",
        body: JSON.stringify({
          email: email.trim(),
          password,
          organization_name: organizationName.trim(),
        }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: string };
        setError(
          body.detail === "EMAIL_EXISTS"
            ? "Ya existe una cuenta registrada con ese correo."
            : body.detail || "No fue posible completar el registro.",
        );
        return;
      }
      setStoredOrgId("");
      router.push("/dashboard");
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
          <span className="badge accent">Plan Inicial</span>
        </div>

        <div>
          <h1>Crear organización</h1>
          <p style={{ marginTop: 4, fontSize: 13 }}>
            Configura tu cuenta administrativa y tu primer espacio documental aislado.
          </p>
        </div>

        <form onSubmit={submit}>
          <label>
            Nombre de la empresa u organización
            <input
              type="text"
              value={organizationName}
              onChange={(e) => setOrganizationName(e.target.value)}
              placeholder="Ej. Estudio Jurídico Pacífico SpA"
              required
            />
          </label>

          <label>
            Correo electrónico corporativo
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="admin@empresa.cl"
              autoComplete="email"
              required
            />
          </label>

          <label>
            Contraseña (mínimo 12 caracteres)
            <input
              type="password"
              minLength={12}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="new-password"
              required
            />
          </label>

          {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}

          <button type="submit" disabled={busy}>
            {busy ? "Creando espacio..." : "Crear cuenta"}
          </button>
        </form>

        <p style={{ fontSize: 13 }}>
          ¿Ya tienes una cuenta?{" "}
          <Link href="/login" style={{ color: "var(--accent)", fontWeight: 500 }}>
            Iniciar sesión
          </Link>
        </p>
      </div>
    </div>
  );
}

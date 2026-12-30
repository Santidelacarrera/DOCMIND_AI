"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { useWorkspace } from "../../lib/workspace";

type SemanticMemoryItem = { id: string; summary: string; created_at: string };

export default function SettingsPage() {
  const { orgs, orgId, role, ready, authenticated, selectOrg, reload } = useWorkspace();
  const canEditOrg = role === "OWNER" || role === "ADMIN";
  const [userEmail, setUserEmail] = useState("");
  const [mfaEnabled, setMfaEnabled] = useState(false);

  const [newOrgName, setNewOrgName] = useState("");
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");

  const [setupSecret, setSetupSecret] = useState<string | null>(null);
  const [otpAuthUri, setOtpAuthUri] = useState<string | null>(null);
  const [totpCode, setTotpCode] = useState("");
  const [disablePassword, setDisablePassword] = useState("");

  const [orgRut, setOrgRut] = useState<string | null>(null);
  const [rutInput, setRutInput] = useState("");
  const [rutError, setRutError] = useState<string | null>(null);
  const [rutSaving, setRutSaving] = useState(false);

  const [memories, setMemories] = useState<SemanticMemoryItem[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadMe = useCallback(async () => {
    const res = await api("/api/v1/auth/me");
    if (res.ok) {
      const me = (await res.json()) as { email?: string; mfa_enabled?: boolean };
      if (me.email) setUserEmail(me.email);
      setMfaEnabled(Boolean(me.mfa_enabled));
    }
  }, []);

  const loadMemories = useCallback(async () => {
    if (!orgId) return;
    const res = await api(`/api/v1/memory/me?organization_id=${orgId}`);
    if (res.ok) setMemories((await res.json()) as SemanticMemoryItem[]);
  }, [orgId]);

  const loadOrgProfile = useCallback(async () => {
    if (!orgId) return;
    const res = await api(`/api/v1/organizations/profile?organization_id=${encodeURIComponent(orgId)}`);
    if (res.ok) {
      const profile = (await res.json()) as { rut: string | null };
      setOrgRut(profile.rut);
      setRutInput(profile.rut ?? "");
      setRutError(null);
    }
  }, [orgId]);

  useEffect(() => {
    void Promise.resolve().then(loadMe);
  }, [loadMe]);

  useEffect(() => {
    void Promise.resolve().then(loadOrgProfile);
  }, [loadOrgProfile]);

  async function saveOrgRut(e: FormEvent) {
    e.preventDefault();
    if (!orgId) return;
    setRutError(null);
    setNotice(null);
    setRutSaving(true);
    try {
      const res = await api(`/api/v1/organizations/profile?organization_id=${encodeURIComponent(orgId)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ rut: rutInput.trim() || null }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
        if (body.detail === "ORGANIZATION_RUT_INVALID") {
          setRutError("El RUT no es válido: revisa el número y el dígito verificador (por ejemplo 76.123.456-0).");
        } else if (res.status === 403) {
          setRutError("Solo el dueño o un administrador de la organización puede cambiar su RUT.");
        } else {
          setRutError("No se pudo guardar el RUT de la organización.");
        }
        return;
      }
      const profile = (await res.json()) as { rut: string | null };
      setOrgRut(profile.rut);
      setRutInput(profile.rut ?? "");
      setNotice(profile.rut ? `RUT de la organización guardado: ${profile.rut}.` : "RUT de la organización borrado.");
    } catch {
      setRutError("No se pudo conectar con el servidor.");
    } finally {
      setRutSaving(false);
    }
  }

  useEffect(() => {
    void Promise.resolve().then(loadMemories);
  }, [loadMemories]);

  async function createOrg(e: FormEvent) {
    e.preventDefault();
    if (!newOrgName.trim()) return;
    setError(null);
    const res = await api(`/api/v1/organizations?name=${encodeURIComponent(newOrgName.trim())}`, {
      method: "POST",
    });
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: string };
      setError(
        body.detail === "ORGANIZATION_CREATION_DISABLED"
          ? "Aquí las organizaciones nuevas las crea quien administra DocMind AI. Escribe a soporte para pedir una."
          : "No se pudo crear la organización.",
      );
      return;
    }
    const created = (await res.json()) as { id: string; name: string };
    setNewOrgName("");
    await reload();
    selectOrg(created.id);
    setNotice(`Organización "${created.name}" creada y seleccionada.`);
  }

  async function changePassword(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setNotice(null);
    if (newPassword.length < 12) {
      setError("La nueva contraseña debe tener al menos 12 caracteres.");
      return;
    }
    const res = await api("/api/v1/auth/change-password", {
      method: "POST",
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
    if (!res.ok) {
      setError("Contraseña actual incorrecta o nueva clave no aceptada.");
      return;
    }
    setCurrentPassword("");
    setNewPassword("");
    setNotice("Contraseña actualizada y sesiones anteriores revocadas.");
  }

  async function revokeAllSessions() {
    setError(null);
    const res = await api("/api/v1/auth/sessions/revoke-all", { method: "POST" });
    if (res.status === 204 || res.ok) {
      setNotice("Todas las sesiones activas fueron revocadas. Inicia sesión nuevamente si es necesario.");
    } else {
      setError("No se pudieron revocar las sesiones.");
    }
  }

  async function beginMfaSetup() {
    setError(null);
    const res = await api("/api/v1/auth/mfa/setup", { method: "POST" });
    if (!res.ok) {
      setError("No se pudo inicializar la configuración MFA.");
      return;
    }
    const data = (await res.json()) as { secret: string; otpauth_uri: string };
    setSetupSecret(data.secret);
    setOtpAuthUri(data.otpauth_uri);
  }

  async function enableMfa(e: FormEvent) {
    e.preventDefault();
    setError(null);
    const res = await api("/api/v1/auth/mfa/enable", {
      method: "POST",
      body: JSON.stringify({ totp_code: totpCode.trim() }),
    });
    if (!res.ok) {
      setError("El código TOTP ingresado no coincide.");
      return;
    }
    setSetupSecret(null);
    setOtpAuthUri(null);
    setTotpCode("");
    setNotice("Autenticación en dos pasos (MFA) activada correctamente.");
    await loadMe();
  }

  async function disableMfa(e: FormEvent) {
    e.preventDefault();
    setError(null);
    const res = await api("/api/v1/auth/mfa/disable", {
      method: "POST",
      body: JSON.stringify({ password: disablePassword, totp_code: totpCode.trim() }),
    });
    if (!res.ok) {
      setError("Contraseña o código TOTP incorrectos.");
      return;
    }
    setDisablePassword("");
    setTotpCode("");
    setNotice("MFA desactivado.");
    await loadMe();
  }

  async function deleteMemory(id: string) {
    if (!orgId) return;
    const res = await api(`/api/v1/memory/me/${id}?organization_id=${orgId}`, { method: "DELETE" });
    if (res.ok) await loadMemories();
  }

  if (ready && !authenticated) {
    return (
      <div className="auth-shell">
        <div className="auth-card">
          <h1>Sesión requerida</h1>
          <Link href="/login" className="btn">
            Iniciar sesión
          </Link>
        </div>
      </div>
    );
  }

  return (
    <AppShell current="settings" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Seguridad y cuenta"
        title="Configuración y verificación en dos pasos"
        description="Administra tu contraseña, autenticación MFA TOTP, sesiones activas, organizaciones y memoria conversacional."
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
      {notice && (
        <div style={{ marginBottom: 14 }}>
          <AlertBanner tone="ok">{notice}</AlertBanner>
        </div>
      )}

      <div className="grid-2">
        <section className="panel stack">
          <div className="section-head">
            <h2>Autenticación en dos pasos (MFA TOTP)</h2>
            <Badge tone={mfaEnabled ? "ok" : "warn"}>{mfaEnabled ? "Activa" : "Inactiva"}</Badge>
          </div>

          {!mfaEnabled ? (
            <>
              <p style={{ fontSize: 13 }}>
                Protege tu cuenta con códigos temporales RFC 6238 compatibles con Google Authenticator o 1Password.
              </p>
              {!setupSecret ? (
                <div>
                  <button type="button" onClick={() => void beginMfaSetup()}>
                    Generar secreto MFA
                  </button>
                </div>
              ) : (
                <form onSubmit={enableMfa}>
                  <AlertBanner tone="neutral">
                    Clave secreta TOTP: <code>{setupSecret}</code>
                  </AlertBanner>
                  {otpAuthUri && (
                    <p style={{ fontSize: 12, wordBreak: "break-all" }}>
                      URI: <code>{otpAuthUri}</code>
                    </p>
                  )}
                  <label>
                    Código TOTP de 6 dígitos para confirmar
                    <input
                      type="text"
                      inputMode="numeric"
                      value={totpCode}
                      onChange={(e) => setTotpCode(e.target.value)}
                      required
                    />
                  </label>
                  <button type="submit">Confirmar y activar MFA</button>
                </form>
              )}
            </>
          ) : (
            <form onSubmit={disableMfa}>
              <label>
                Contraseña actual
                <input
                  type="password"
                  value={disablePassword}
                  onChange={(e) => setDisablePassword(e.target.value)}
                  required
                />
              </label>
              <label>
                Código TOTP actual
                <input
                  type="text"
                  inputMode="numeric"
                  value={totpCode}
                  onChange={(e) => setTotpCode(e.target.value)}
                  required
                />
              </label>
              <button type="submit" className="btn-danger">
                Desactivar MFA
              </button>
            </form>
          )}
        </section>

        <section className="panel stack">
          <h2>Cambiar contraseña y revocar sesiones</h2>
          <form onSubmit={changePassword}>
            <label>
              Contraseña actual
              <input
                type="password"
                value={currentPassword}
                onChange={(e) => setCurrentPassword(e.target.value)}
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
            <button type="submit">Actualizar contraseña</button>
          </form>

          <div style={{ borderTop: "1px solid var(--border-subtle)", paddingTop: 12 }}>
            <button type="button" className="btn-secondary" onClick={() => void revokeAllSessions()}>
              Cerrar todas mis sesiones activas
            </button>
          </div>
        </section>

        <section className="panel stack">
          <div className="section-head">
            <h2>RUT de la organización</h2>
            <Badge tone={orgRut ? "ok" : "warn"}>{orgRut ? orgRut : "Sin RUT"}</Badge>
          </div>
          <p style={{ fontSize: 13 }}>
            El libro de compras de Tributario incluye solo los documentos cuyo RUT receptor es este. Sin RUT guardado,
            incluye todos los documentos tributarios.
          </p>
          <form onSubmit={saveOrgRut}>
            <label>
              RUT (con dígito verificador)
              <input
                type="text"
                value={rutInput}
                onChange={(e) => setRutInput(e.target.value)}
                placeholder="Ej. 76.123.456-0"
                maxLength={32}
                disabled={!canEditOrg || rutSaving}
                aria-invalid={rutError ? true : undefined}
                aria-describedby={rutError ? "org-rut-error" : undefined}
              />
            </label>
            {rutError && (
              <p id="org-rut-error" role="alert" style={{ fontSize: 13, color: "var(--danger)" }}>
                {rutError}
              </p>
            )}
            {canEditOrg ? (
              <button type="submit" disabled={rutSaving}>
                Guardar RUT
              </button>
            ) : (
              <p style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                Solo el dueño o un administrador puede cambiarlo.
              </p>
            )}
          </form>
        </section>

        <section className="panel stack">
          <h2>Crear nueva organización</h2>
          <form onSubmit={createOrg}>
            <label>
              Razón social o nombre del espacio
              <input
                type="text"
                value={newOrgName}
                onChange={(e) => setNewOrgName(e.target.value)}
                placeholder="Ej. Constructora Sur Ltda."
                required
              />
            </label>
            <button type="submit">Crear organización</button>
          </form>
        </section>

        <section className="panel stack">
          <div className="section-head">
            <h2>Memoria semántica guardada</h2>
            <Badge>{memories.length}</Badge>
          </div>
          {memories.length === 0 ? (
            <EmptyState
              title="Sin memorias almacenadas"
              description="Los hechos de contexto que el asistente consolide para ti aparecerán aquí y podrás eliminarlos."
            />
          ) : (
            <ul className="clean-list">
              {memories.map((m) => (
                <li key={m.id}>
                  <span style={{ fontSize: 13 }}>{m.summary}</span>
                  <button
                    type="button"
                    className="btn-ghost btn-sm"
                    style={{ color: "var(--danger)" }}
                    onClick={() => void deleteMemory(m.id)}
                  >
                    Olvidar
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </AppShell>
  );
}

"use client";

import Link from "next/link";
import { FormEvent, ReactNode, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { count } from "../../lib/fieldLabels";
import { formatDateCL } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import "./settings.css";

type SemanticMemoryItem = { id: string; summary: string; created_at: string };

type Place = "clave" | "pasos" | "sesiones" | "rut" | "empresa";

const PASSWORD_ERRORS: Record<string, string> = {
  INVALID_CREDENTIALS: "Esa no es tu contraseña actual. Escríbela de nuevo.",
  PASSWORD_TOO_SIMPLE: "La contraseña nueva repite muy pocas letras. Mézclalas un poco más.",
  PASSWORD_CONTAINS_EMAIL: "La contraseña nueva no puede llevar tu nombre de correo.",
  PASSWORD_TOO_COMMON: "La contraseña nueva es de las primeras que alguien probaría. Elige otra.",
};

/** One thing to adjust: what it is on the left, what you do about it on the right. */
function Row({ title, about, children }: { title: string; about?: ReactNode; children: ReactNode }) {
  return (
    <div className="settings-row">
      <div className="settings-what">
        <h3>{title}</h3>
        {about && <p>{about}</p>}
      </div>
      <div className="settings-do">{children}</div>
    </div>
  );
}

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
  // The last answer, shown in the row it belongs to.
  const [said, setSaid] = useState<{ at: Place; bad: boolean; text: ReactNode } | null>(null);
  const tell = (at: Place, text: ReactNode) => setSaid({ at, bad: false, text });
  const fail = (at: Place, text: ReactNode) => setSaid({ at, bad: true, text });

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
    setSaid(null);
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
          setRutError("Ese RUT no calza con su dígito verificador. Revisa los números.");
        } else if (res.status === 403) {
          setRutError("Solo el dueño o un administrador puede cambiar el RUT.");
        } else {
          setRutError("No se pudo guardar el RUT. Prueba de nuevo en un momento.");
        }
        return;
      }
      const profile = (await res.json()) as { rut: string | null };
      setOrgRut(profile.rut);
      setRutInput(profile.rut ?? "");
      tell("rut", profile.rut ? `RUT guardado: ${profile.rut}.` : "RUT borrado.");
    } catch {
      setRutError("No hay conexión con el servidor. Revisa tu internet y prueba de nuevo.");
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
    setSaid(null);
    const res = await api(`/api/v1/organizations?name=${encodeURIComponent(newOrgName.trim())}`, {
      method: "POST",
    });
    if (!res.ok) {
      fail("empresa", "No se pudo crear la empresa. Prueba de nuevo en un momento.");
      return;
    }
    const created = (await res.json()) as { id: string; name: string };
    setNewOrgName("");
    await reload();
    selectOrg(created.id);
    tell("empresa", `"${created.name}" creada. Ya estás trabajando en ella.`);
  }

  async function changePassword(e: FormEvent) {
    e.preventDefault();
    setSaid(null);
    if (newPassword.length < 12) {
      fail("clave", "La nueva contraseña debe tener al menos 12 caracteres.");
      return;
    }
    const res = await api("/api/v1/auth/change-password", {
      method: "POST",
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
      fail(
        "clave",
        PASSWORD_ERRORS[String(body.detail)] ??
          (res.status === 429
            ? "Van muchos intentos seguidos. Espera un minuto y prueba de nuevo."
            : "No se pudo cambiar la contraseña. Prueba de nuevo en un momento."),
      );
      return;
    }
    setCurrentPassword("");
    setNewPassword("");
    tell("clave", "Contraseña cambiada. Cerramos tus sesiones en los otros equipos; aquí sigues adentro.");
  }

  async function revokeAllSessions() {
    setSaid(null);
    const res = await api("/api/v1/auth/sessions/revoke-all", { method: "POST" });
    if (res.status === 204 || res.ok) {
      tell(
        "sesiones",
        <>
          Cerramos todas tus sesiones, también esta. Para seguir trabajando,{" "}
          <Link href="/login" className="back-link">
            inicia sesión
          </Link>
          .
        </>,
      );
    } else {
      fail("sesiones", "No se pudieron cerrar las sesiones. Prueba de nuevo en un momento.");
    }
  }

  async function beginMfaSetup() {
    setSaid(null);
    const res = await api("/api/v1/auth/mfa/setup", { method: "POST" });
    if (!res.ok) {
      fail("pasos", "No se pudo empezar. Prueba de nuevo en un momento.");
      return;
    }
    const data = (await res.json()) as { secret: string; otpauth_uri: string };
    setSetupSecret(data.secret);
    setOtpAuthUri(data.otpauth_uri);
  }

  async function enableMfa(e: FormEvent) {
    e.preventDefault();
    setSaid(null);
    const res = await api("/api/v1/auth/mfa/enable", {
      method: "POST",
      body: JSON.stringify({ totp_code: totpCode.trim() }),
    });
    if (!res.ok) {
      fail("pasos", "Ese código no calza. Escribe el que muestra ahora tu app: cambia a cada rato.");
      return;
    }
    setSetupSecret(null);
    setOtpAuthUri(null);
    setTotpCode("");
    tell("pasos", "Verificación en dos pasos activada. Desde ahora te pediremos el código al entrar.");
    await loadMe();
  }

  async function disableMfa(e: FormEvent) {
    e.preventDefault();
    setSaid(null);
    const res = await api("/api/v1/auth/mfa/disable", {
      method: "POST",
      body: JSON.stringify({ password: disablePassword, totp_code: totpCode.trim() }),
    });
    if (!res.ok) {
      fail("pasos", "La contraseña o el código no calzan. Escríbelos de nuevo.");
      return;
    }
    setDisablePassword("");
    setTotpCode("");
    tell("pasos", "Verificación en dos pasos desactivada. Ahora entras solo con tu contraseña.");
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
          <p>Inicia sesión para ver tus ajustes.</p>
          <Link href="/login" className="btn">
            Iniciar sesión
          </Link>
        </div>
      </div>
    );
  }

  const answer = (at: Place) =>
    said?.at === at && (
      <AlertBanner tone={said.bad ? "danger" : "ok"} role={said.bad ? "alert" : "status"}>
        {said.text}
      </AlertBanner>
    );

  return (
    <AppShell current="settings" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader title="Ajustes" />

      <div className="stack">
        <section className="panel settings-part">
          <h2>Tu cuenta</h2>

          {userEmail && (
            <Row title="Correo">
              <p className="printed">{userEmail}</p>
            </Row>
          )}

          <Row title="Contraseña">
            <details className="settings-fold">
              <summary>Cambiar contraseña</summary>
              <form onSubmit={changePassword}>
                <label>
                  Contraseña actual
                  <input
                    type="password"
                    value={currentPassword}
                    onChange={(e) => setCurrentPassword(e.target.value)}
                    autoComplete="current-password"
                    required
                  />
                </label>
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
                <button type="submit">Guardar contraseña</button>
              </form>
            </details>
            {answer("clave")}
          </Row>

          <Row
            title="Verificación en dos pasos"
            about="Al entrar, además de tu contraseña, te pedimos un código que aparece en una app de tu teléfono."
          >
            {mfaEnabled ? (
              <>
                <p>Está activada.</p>
                <details className="settings-fold">
                  <summary>Desactivar</summary>
                  <form onSubmit={disableMfa}>
                    <label>
                      Contraseña actual
                      <input
                        type="password"
                        value={disablePassword}
                        onChange={(e) => setDisablePassword(e.target.value)}
                        autoComplete="current-password"
                        required
                      />
                    </label>
                    <label>
                      Código que muestra tu app
                      <input
                        type="text"
                        inputMode="numeric"
                        autoComplete="one-time-code"
                        value={totpCode}
                        onChange={(e) => setTotpCode(e.target.value)}
                        required
                      />
                    </label>
                    <button type="submit" className="btn-danger">
                      Desactivar la verificación
                    </button>
                  </form>
                </details>
              </>
            ) : !setupSecret ? (
              <>
                <p>Está desactivada. Necesitas una app como Google Authenticator o 1Password.</p>
                <button type="button" className="btn-secondary" onClick={() => void beginMfaSetup()}>
                  Activar la verificación
                </button>
              </>
            ) : (
              <form onSubmit={enableMfa}>
                <ol className="settings-steps">
                  <li>Abre la app en tu teléfono y elige agregar una cuenta con una clave.</li>
                  <li>
                    Escribe esta clave en la app:
                    <code className="settings-secret">{setupSecret}</code>
                    {otpAuthUri && (
                      <details>
                        <summary>La app me pide una dirección</summary>
                        <code className="settings-secret">{otpAuthUri}</code>
                      </details>
                    )}
                  </li>
                  <li>
                    <label>
                      Escribe aquí el código de 6 números que te da
                      <input
                        type="text"
                        inputMode="numeric"
                        autoComplete="one-time-code"
                        value={totpCode}
                        onChange={(e) => setTotpCode(e.target.value)}
                        required
                      />
                    </label>
                  </li>
                </ol>
                <button type="submit">Terminar de activar</button>
              </form>
            )}
            {answer("pasos")}
          </Row>

          <Row
            title="Sesiones abiertas"
            about="Por si perdiste el teléfono o entraste en un computador que no es tuyo."
          >
            <button type="button" className="btn-secondary" onClick={() => void revokeAllSessions()}>
              Cerrar todas mis sesiones
            </button>
            <p className="quiet">También se cierra esta: vas a tener que entrar de nuevo.</p>
            {answer("sesiones")}
          </Row>
        </section>

        <section className="panel settings-part">
          <h2>Tu empresa</h2>

          <Row
            title="RUT"
            about="Con el RUT guardado, el libro de compras de Impuestos toma solo los documentos recibidos por ese RUT. Sin él, toma todos los documentos tributarios."
          >
            {!orgRut && (
              <p>
                <Badge tone="warn">Todavía no hay un RUT guardado</Badge>
              </p>
            )}
            <form onSubmit={saveOrgRut}>
              <label>
                RUT de la empresa, con dígito verificador
                <input
                  type="text"
                  value={rutInput}
                  onChange={(e) => setRutInput(e.target.value)}
                  placeholder="77.777.777-7"
                  maxLength={32}
                  disabled={!canEditOrg || rutSaving}
                  aria-invalid={rutError ? true : undefined}
                  aria-describedby={rutError ? "org-rut-error" : undefined}
                />
              </label>
              {rutError && (
                <p id="org-rut-error" role="alert" className="error">
                  {rutError}
                </p>
              )}
              {canEditOrg ? (
                <button type="submit" className="btn-secondary" disabled={rutSaving}>
                  Guardar RUT
                </button>
              ) : (
                <p className="quiet">Solo el dueño o un administrador puede cambiarlo.</p>
              )}
            </form>
            {answer("rut")}
          </Row>

          <Row
            title="Otra empresa"
            about="Cada una tiene sus propios documentos, proyectos y personas. Cambias de una a otra desde el menú."
          >
            <details className="settings-fold">
              <summary>Agregar otra empresa</summary>
              <form onSubmit={createOrg}>
                <label>
                  Razón social o como la llamen
                  <input
                    type="text"
                    value={newOrgName}
                    onChange={(e) => setNewOrgName(e.target.value)}
                    placeholder="Ferretería El Roble Ltda."
                    required
                  />
                </label>
                <button type="submit">Agregar empresa</button>
              </form>
            </details>
            {answer("empresa")}
          </Row>
        </section>

        <section className="panel settings-part">
          <h2>Lo que el asistente recuerda de ti</h2>
          {memories.length === 0 ? (
            <p className="settings-none">
              Por ahora, nada. Si en una conversación el asistente guarda algo para responderte mejor, lo vas a ver aquí y
              podrás borrarlo.
            </p>
          ) : (
            <>
              <p>
                Guardó {count(memories.length, "cosa", "cosas")} de tus conversaciones para responderte mejor. Borra lo que
                no quieras que use.
              </p>
              <ul className="clean-list settings-memories">
                {memories.map((m) => (
                  <li key={m.id}>
                    <span>
                      {m.summary} <span className="quiet">Desde el {formatDateCL(m.created_at)}</span>
                    </span>
                    <button
                      type="button"
                      className="btn-ghost btn-sm danger"
                      aria-label={`Olvidar: ${m.summary}`}
                      onClick={() => void deleteMemory(m.id)}
                    >
                      Olvidar
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>
      </div>
    </AppShell>
  );
}

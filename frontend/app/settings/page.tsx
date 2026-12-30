"use client";

import Link from "next/link";
import { FormEvent, ReactNode, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import RowMenu from "../../components/RowMenu";
import { AlertBanner, Badge, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { APP_NAME } from "../../lib/brand";
import { formatDateCL } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import "./settings.css";

type SemanticMemoryItem = { id: string; text: string; created_at: string };

type Place = "clave" | "pasos" | "sesiones" | "rut" | "empresa";

const PASSWORD_ERRORS: Record<string, string> = {
  INVALID_CREDENTIALS: "Esa no es tu contraseña actual. Escríbela de nuevo.",
  PASSWORD_TOO_SIMPLE: "La contraseña nueva repite muy pocas letras. Mézclalas un poco más.",
  PASSWORD_CONTAINS_EMAIL: "La contraseña nueva no puede llevar tu nombre de correo.",
  PASSWORD_TOO_COMMON: "La contraseña nueva es de las primeras que alguien probaría. Elige otra.",
};

/** One thing to adjust: its name on the left, what you do about it on the right. */
function Row({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="settings-row">
      <h3>{title}</h3>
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

  const [orgRut, setOrgRut] = useState<string | null | undefined>(undefined); // undefined: not known yet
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
      const body = (await res.json().catch(() => ({}))) as { detail?: string };
      fail(
        "empresa",
        body.detail === "ORGANIZATION_CREATION_DISABLED"
          ? `Aquí las empresas nuevas las crea quien administra ${APP_NAME}. Escribe a soporte para pedir una.`
          : "No se pudo crear la empresa. Prueba de nuevo en un momento.",
      );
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
              <summary>
                Cambiar<span className="sr-only"> contraseña</span>
              </summary>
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

          <Row title="Verificación en dos pasos">
            {mfaEnabled ? (
              <>
                <p>Activada</p>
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
              <button type="button" className="btn-secondary" onClick={() => void beginMfaSetup()}>
                Activar<span className="sr-only"> la verificación</span>
              </button>
            ) : (
              <form onSubmit={enableMfa}>
                <p>Al entrar, además de tu contraseña, te pediremos un código de una app de tu teléfono.</p>
                <ol className="settings-steps">
                  <li>Abre una app como Google Authenticator o 1Password y agrega una cuenta con una clave.</li>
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
                      Escribe aquí el código de 6 números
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
                <div className="toolbar">
                  <button type="submit">Terminar de activar</button>
                  <button
                    type="button"
                    className="btn-ghost"
                    onClick={() => {
                      setSetupSecret(null);
                      setOtpAuthUri(null);
                      setTotpCode("");
                      setSaid(null);
                    }}
                  >
                    Ahora no
                  </button>
                </div>
              </form>
            )}
            {answer("pasos")}
          </Row>

          <Row title="Sesiones abiertas">
            <details className="settings-fold">
              <summary>
                Cerrar todas<span className="sr-only"> mis sesiones</span>
              </summary>
              <p>También se cierra esta: vas a tener que entrar de nuevo.</p>
              <button type="button" onClick={() => void revokeAllSessions()}>
                Cerrar mis sesiones
              </button>
            </details>
            {answer("sesiones")}
          </Row>
        </section>

        <section className="panel settings-part">
          <h2>Tu empresa</h2>

          <Row title="RUT">
            {orgRut ? <p className="tabular">{orgRut}</p> : orgRut === null && <Badge tone="warn">Falta</Badge>}
            {canEditOrg ? (
              <details className="settings-fold" open={orgRut === null}>
                <summary>
                  {orgRut === null ? "Agregar" : "Cambiar"}
                  <span className="sr-only"> el RUT</span>
                </summary>
                <p>
                  Con el RUT guardado, el libro de compras toma solo lo que recibió ese RUT. Sin él, toma todos los
                  documentos tributarios.
                </p>
                <form onSubmit={saveOrgRut}>
                  <label>
                    RUT de la empresa
                    <input
                      type="text"
                      value={rutInput}
                      onChange={(e) => setRutInput(e.target.value)}
                      placeholder="77.777.777-7"
                      maxLength={32}
                      disabled={rutSaving}
                      aria-invalid={rutError ? true : undefined}
                      aria-describedby={rutError ? "org-rut-error" : undefined}
                    />
                  </label>
                  {rutError && (
                    <p id="org-rut-error" role="alert" className="error">
                      {rutError}
                    </p>
                  )}
                  <button type="submit" disabled={rutSaving}>
                    Guardar RUT
                  </button>
                </form>
              </details>
            ) : (
              <p className="quiet">Lo cambia el dueño o un administrador.</p>
            )}
            {answer("rut")}
          </Row>

          <Row title="Otra empresa">
            <details className="settings-fold">
              <summary>
                Agregar<span className="sr-only"> otra empresa</span>
              </summary>
              <p>Tendrá sus propios documentos, proyectos y personas. Cambias de una a otra desde el menú.</p>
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
            <p>Nada por ahora.</p>
          ) : (
            <ul className="clean-list settings-memories">
              {memories.map((m) => (
                <li key={m.id}>
                  <span>
                    {m.text} <span className="quiet">{formatDateCL(m.created_at)}</span>
                  </span>
                  <RowMenu label={`Opciones de «${m.text}»`}>
                    <button
                      type="button"
                      className="btn-ghost btn-sm danger"
                      aria-label={`Olvidar: ${m.text}`}
                      onClick={() => void deleteMemory(m.id)}
                    >
                      Olvidar
                    </button>
                  </RowMenu>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </AppShell>
  );
}

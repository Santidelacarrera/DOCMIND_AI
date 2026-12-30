"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import RowMenu from "../../components/RowMenu";
import { AlertBanner, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { count } from "../../lib/fieldLabels";
import { formatDateCL, translateRole } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import ConfirmInRow from "./ConfirmInRow";
import "./members.css";

type Member = { user_id: string; email: string; role: string };
type Invitation = { id: string; email: string; role: string; status: string; created_at: string; expires_at?: string };

const INVITATION_STATUS: Record<string, string> = {
  ACCEPTED: "Aceptada",
  REVOKED: "Anulada",
};

// Codes of /members and /invitations, in words.
const ERRORS: Record<string, string> = {
  ALREADY_MEMBER: "Esa persona ya está en la oficina.",
  INVITATION_ALREADY_PENDING: "Ya le mandaste una invitación y todavía no responde.",
  LAST_OWNER: "Tiene que quedar al menos un propietario. Nombra a otro antes de hacer este cambio.",
  OWNER_REQUIRED: "Solo un propietario puede nombrar, cambiar o quitar a otro propietario.",
  MEMBER_NOT_FOUND: "Esa persona ya no está en la oficina.",
  QUOTA_EXCEEDED: "Tu plan no permite más personas. Puedes cambiarlo en Plan y facturación.",
};

function errorText(detail: unknown, fallback: string): string {
  if (typeof detail !== "string" || !detail) return fallback;
  return ERRORS[detail] ?? `${fallback} (${detail})`;
}

export default function MembersPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [members, setMembers] = useState<Member[]>([]);
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState("MEMBER");
  const [inviting, setInviting] = useState(false);
  const [removing, setRemoving] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api("/api/v1/auth/me").then(async (res) => {
      if (res.ok) {
        const me = (await res.json()) as { email?: string };
        if (me.email) setUserEmail(me.email);
      }
    });
  }, []);

  const load = useCallback(async () => {
    if (!orgId) return;
    const [mRes, iRes] = await Promise.all([
      api(`/api/v1/members?organization_id=${orgId}`),
      api(`/api/v1/invitations?organization_id=${orgId}`),
    ]);
    setLoaded(true);
    if (mRes.ok) setMembers((await mRes.json()) as Member[]);
    if (iRes.ok) setInvitations((await iRes.json()) as Invitation[]);
  }, [orgId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function sendInvite(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !inviteEmail.trim()) return;
    setError(null);
    setNotice(null);
    const res = await api(`/api/v1/invitations?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({ email: inviteEmail.trim(), role: inviteRole }),
    });
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
      setError(errorText(body.detail, "No se pudo mandar la invitación."));
      return;
    }
    const created = (await res.json()) as { token?: string; email?: string };
    setInviteEmail("");
    setInviting(false);
    setNotice(
      created.token
        ? `Invitación creada para ${created.email}. Código de prueba: ${created.token}`
        : `Invitación enviada a ${created.email}.`,
    );
    await load();
  }

  async function updateRole(userId: string, nextRole: string) {
    if (!orgId) return;
    setError(null);
    const res = await api(
      `/api/v1/members/${userId}?organization_id=${orgId}&role=${encodeURIComponent(nextRole)}`,
      { method: "PATCH" },
    );
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
      setError(errorText(body.detail, "No se pudo cambiar el rol."));
      return;
    }
    setNotice("Rol cambiado.");
    await load();
  }

  /** Null when it worked, or why it did not. */
  async function removeMember(member: Member): Promise<string | null> {
    if (!orgId) return null;
    setError(null);
    setNotice(null);
    const res = await api(`/api/v1/members/${member.user_id}?organization_id=${orgId}`, { method: "DELETE" });
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
      return errorText(body.detail, "No se pudo quitar a esa persona.");
    }
    setRemoving(null);
    setNotice(`${member.email} ya no puede entrar a esta oficina.`);
    await load();
    return null;
  }

  async function revokeInvitation(id: string) {
    if (!orgId) return;
    setError(null);
    const res = await api(`/api/v1/invitations/${id}?organization_id=${orgId}`, { method: "DELETE" });
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
      setError(errorText(body.detail, "No se pudo anular la invitación."));
      return;
    }
    setNotice("Invitación anulada.");
    await load();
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

  const isPending = (inv: Invitation) => inv.status.toUpperCase() === "PENDING";
  const pending = invitations.filter(isPending);
  const past = invitations.filter((inv) => !isPending(inv));

  return (
    <AppShell current="members" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        title="Personas"
        actions={
          !inviting && (
            <button type="button" onClick={() => setInviting(true)}>
              Invitar a alguien
            </button>
          )
        }
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
      {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}

      <div className="stack">
        {inviting && (
          <form onSubmit={sendInvite} className="members-invite" aria-label="Invitar a alguien">
            <label>
              Correo
              <input
                type="email"
                autoFocus
                value={inviteEmail}
                onChange={(e) => setInviteEmail(e.target.value)}
                placeholder="colega@oficina.cl"
                required
              />
            </label>
            <label>
              Rol
              <select value={inviteRole} onChange={(e) => setInviteRole(e.target.value)}>
                <option value="VIEWER">Lector</option>
                <option value="MEMBER">Miembro</option>
                <option value="ADMIN">Administrador</option>
              </select>
            </label>
            <div className="toolbar">
              <button type="submit">Enviar invitación</button>
              <button type="button" className="btn-ghost" onClick={() => setInviting(false)}>
                Cancelar
              </button>
            </div>
          </form>
        )}

        <section className="stack" aria-labelledby="members-list-title">
          <h2 id="members-list-title" className={members.length > 0 ? undefined : "sr-only"}>
            {members.length > 0 ? count(members.length, "persona", "personas") : "Quién entra a esta oficina"}
          </h2>
          {!loaded && <p className="quiet">Buscando a las personas</p>}
          {loaded && members.length === 0 && (
            <EmptyState
              title="No puedes ver esta lista"
              description="Solo la ve un propietario o un administrador."
            />
          )}
          {members.length > 0 && (
            <ul className="clean-list members-list">
              {members.map((m) => (
                <li key={m.user_id}>
                  <div>
                    <strong>{m.email}</strong>
                    {m.email === userEmail && " (tú)"}
                  </div>
                  <select
                    aria-label={`Rol de ${m.email}`}
                    value={m.role}
                    onChange={(e) => void updateRole(m.user_id, e.target.value)}
                  >
                    <option value="OWNER">Propietario</option>
                    <option value="ADMIN">Administrador</option>
                    <option value="MEMBER">Miembro</option>
                    <option value="VIEWER">Lector</option>
                  </select>
                  <RowMenu label={`Opciones de ${m.email}`}>
                    <button
                      type="button"
                      className="btn-ghost danger"
                      aria-label={`Quitar a ${m.email}`}
                      onClick={() => setRemoving(m.user_id)}
                    >
                      Quitar
                    </button>
                  </RowMenu>
                  {removing === m.user_id && (
                    <ConfirmInRow
                      question={`¿Quitar a ${m.email}? No va a poder entrar más a esta oficina.`}
                      action="Quitar"
                      onConfirm={() => removeMember(m)}
                      onCancel={() => setRemoving(null)}
                    />
                  )}
                </li>
              ))}
            </ul>
          )}
          <details className="more-filters">
            <summary>Qué puede hacer cada rol</summary>
            <dl className="members-roles">
              <dt>Lector</dt>
              <dd>Lee y consulta.</dd>
              <dt>Miembro</dt>
              <dd>Además sube documentos, revisa y corrige.</dd>
              <dt>Administrador</dt>
              <dd>Además invita y quita personas, y maneja las claves de API.</dd>
              <dt>Propietario</dt>
              <dd>Además, es el único que nombra o quita a otro propietario.</dd>
            </dl>
            <p>
              Un lector o un miembro ve solo los proyectos que le abras en <Link href="/projects">Proyectos</Link>.
            </p>
          </details>
        </section>

        {pending.length > 0 && (
          <section className="stack" aria-labelledby="members-invitations-title">
            <h2 id="members-invitations-title">Invitaciones sin responder</h2>
            <ul className="clean-list members-list members-invitations">
              {pending.map((inv) => (
                <li key={inv.id}>
                  <strong>{inv.email}</strong>
                  <span className="quiet">
                    {translateRole(inv.role)}
                    {inv.expires_at && `, vence el ${formatDateCL(inv.expires_at)}`}
                  </span>
                  <RowMenu label={`Opciones de la invitación a ${inv.email}`}>
                    <button
                      type="button"
                      className="btn-ghost danger"
                      aria-label={`Anular la invitación a ${inv.email}`}
                      onClick={() => void revokeInvitation(inv.id)}
                    >
                      Anular
                    </button>
                  </RowMenu>
                </li>
              ))}
            </ul>
          </section>
        )}
        {past.length > 0 && (
          <details className="more-filters">
            <summary>Invitaciones anteriores</summary>
            <ul className="clean-list members-past">
              {past.map((inv) => (
                <li key={inv.id}>
                  <span>{inv.email}</span>
                  <span className="quiet">
                    {translateRole(inv.role)}, {(INVITATION_STATUS[inv.status.toUpperCase()] ?? inv.status).toLowerCase()},
                    enviada el {formatDateCL(inv.created_at)}
                  </span>
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
    </AppShell>
  );
}

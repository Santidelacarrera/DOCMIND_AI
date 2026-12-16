"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { formatDateTimeCL, translateRole } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";

type Member = { user_id: string; email: string; role: string; created_at: string };
type Invitation = { id: string; email: string; role: string; status: string; created_at: string };

export default function MembersPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [members, setMembers] = useState<Member[]>([]);
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState("member");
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
      const body = (await res.json().catch(() => ({}))) as { detail?: string };
      setError(body.detail || "No se pudo emitir la invitación.");
      return;
    }
    const created = (await res.json()) as { token?: string; email?: string };
    setInviteEmail("");
    setNotice(
      created.token
        ? `Invitación emitida para ${created.email}. Token sandbox: ${created.token}`
        : `Invitación enviada a ${created.email}.`,
    );
    await load();
  }

  async function updateRole(userId: string, nextRole: string) {
    if (!orgId) return;
    setError(null);
    const res = await api(`/api/v1/members/${userId}?organization_id=${orgId}`, {
      method: "PATCH",
      body: JSON.stringify({ role: nextRole }),
    });
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: string };
      setError(body.detail || "No se pudo cambiar el rol.");
      return;
    }
    setNotice("Rol actualizado.");
    await load();
  }

  async function removeMember(userId: string) {
    if (!orgId) return;
    setError(null);
    const res = await api(`/api/v1/members/${userId}?organization_id=${orgId}`, { method: "DELETE" });
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: string };
      setError(body.detail || "No se pudo quitar al miembro.");
      return;
    }
    setNotice("Miembro desvinculado de la organización.");
    await load();
  }

  async function revokeInvitation(id: string) {
    if (!orgId) return;
    const res = await api(`/api/v1/invitations/${id}?organization_id=${orgId}`, { method: "DELETE" });
    if (res.ok) {
      setNotice("Invitación revocada.");
      await load();
    }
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
    <AppShell current="members" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Control de acceso RBAC"
        title="Miembros e invitaciones"
        description="Administra usuarios autorizados, asigna roles de mínimo privilegio y emite invitaciones con vencimiento."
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
            <h2>Miembros activos</h2>
            <Badge>{members.length}</Badge>
          </div>
          {members.length === 0 ? (
            <EmptyState
              title="Sin miembros visibles"
              description="Solo los miembros con permisos de administración pueden gestionar usuarios."
            />
          ) : (
            <ul className="clean-list">
              {members.map((m) => (
                <li key={m.user_id}>
                  <div>
                    <strong>{m.email}</strong>
                    <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                      Rol: {translateRole(m.role)} · Desde {formatDateTimeCL(m.created_at)}
                    </div>
                  </div>
                  <div className="toolbar">
                    <select
                      aria-label={`Rol de ${m.email}`}
                      value={m.role}
                      onChange={(e) => void updateRole(m.user_id, e.target.value)}
                      style={{ width: 140 }}
                    >
                      <option value="owner">Propietario</option>
                      <option value="admin">Administrador</option>
                      <option value="member">Miembro</option>
                      <option value="viewer">Lector</option>
                    </select>
                    <button
                      type="button"
                      className="btn-ghost btn-sm"
                      style={{ color: "var(--danger)" }}
                      onClick={() => void removeMember(m.user_id)}
                    >
                      Quitar
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="panel stack">
          <h2>Invitar nuevo usuario</h2>
          <form onSubmit={sendInvite}>
            <label>
              Correo electrónico corporativo
              <input
                type="email"
                value={inviteEmail}
                onChange={(e) => setInviteEmail(e.target.value)}
                placeholder="colega@empresa.cl"
                required
              />
            </label>
            <label>
              Rol inicial
              <select value={inviteRole} onChange={(e) => setInviteRole(e.target.value)}>
                <option value="viewer">Lector (solo lectura)</option>
                <option value="member">Miembro (cargar, revisar y consultar)</option>
                <option value="admin">Administrador (gestión de usuarios y API)</option>
              </select>
            </label>
            <button type="submit">Enviar invitación</button>
          </form>

          <div className="section-head" style={{ marginTop: 8 }}>
            <h2>Invitaciones emitidas</h2>
            <Badge>{invitations.length}</Badge>
          </div>
          {invitations.length === 0 ? (
            <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>Sin invitaciones recientes.</p>
          ) : (
            <ul className="clean-list">
              {invitations.map((inv) => (
                <li key={inv.id}>
                  <div>
                    <strong>{inv.email}</strong>
                    <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                      {translateRole(inv.role)} · {inv.status}
                    </div>
                  </div>
                  {inv.status === "pending" && (
                    <button
                      type="button"
                      className="btn-ghost btn-sm"
                      style={{ color: "var(--danger)" }}
                      onClick={() => void revokeInvitation(inv.id)}
                    >
                      Revocar
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </AppShell>
  );
}

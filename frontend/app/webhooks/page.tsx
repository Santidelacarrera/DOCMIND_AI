"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { planFeatureMessage } from "../../lib/billing";
import { formatDateTimeCL } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";

type WebhookRow = {
  id: string;
  url: string;
  description: string | null;
  events: string[];
  project_ids: string[] | null;
  active: boolean;
  last_delivery_at: string | null;
  last_delivery_status: string | null;
};

type Project = { id: string; name: string };

export default function WebhooksPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [hooks, setHooks] = useState<WebhookRow[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [url, setUrl] = useState("");
  const [description, setDescription] = useState("");
  const [events, setEvents] = useState<string[]>(["document.completed"]);
  const [selectedProjects, setSelectedProjects] = useState<string[]>([]);
  const [signingSecret, setSigningSecret] = useState<string | null>(null);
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
    const [wRes, pRes] = await Promise.all([
      api(`/api/v1/webhooks?organization_id=${orgId}`),
      api(`/api/v1/projects?organization_id=${orgId}`),
    ]);
    if (wRes.ok) setHooks((await wRes.json()) as WebhookRow[]);
    if (pRes.ok) setProjects((await pRes.json()) as Project[]);
  }, [orgId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function createHook(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !url.trim() || events.length === 0) return;
    setError(null);
    setNotice(null);
    setSigningSecret(null);
    const res = await api(`/api/v1/webhooks?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({
        url: url.trim(),
        description: description.trim() || null,
        events,
        project_ids: selectedProjects.length > 0 ? selectedProjects : null,
      }),
    });
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: string };
      setError(
        planFeatureMessage(body.detail, "los webhooks") ??
          (body.detail || "No se pudo registrar el webhook (verifica URL HTTPS válida)."),
      );
      return;
    }
    const created = (await res.json()) as { signing_secret?: string };
    setSigningSecret(created.signing_secret ?? null);
    setNotice("Webhook creado. Guarda ahora el secreto de firma.");
    setUrl("");
    setDescription("");
    setSelectedProjects([]);
    await load();
  }

  async function removeHook(id: string) {
    if (!orgId) return;
    setError(null);
    const res = await api(`/api/v1/webhooks/${id}?organization_id=${orgId}`, { method: "DELETE" });
    if (res.ok) {
      setSigningSecret(null);
      setNotice("Webhook eliminado.");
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
    <AppShell current="webhooks" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Notificaciones salientes"
        title="Webhooks firmados con HMAC"
        description="Recibe avisos en tiempo real cuando un documento finaliza o falla su procesamiento, con protección SSRF y verificación criptográfica."
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
      {(notice || signingSecret) && (
        <div style={{ marginBottom: 14 }}>
          <AlertBanner tone={signingSecret ? "warn" : "ok"}>
            {notice}
            {signingSecret && (
              <>
                {" "}
                Secreto HMAC: <code>{signingSecret}</code>
              </>
            )}
          </AlertBanner>
        </div>
      )}

      <div className="grid-2">
        <section className="panel stack">
          <h2>Registrar nuevo webhook</h2>
          <form onSubmit={createHook}>
            <label>
              URL de destino (HTTPS)
              <input
                type="url"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="https://api.tuempresa.cl/webhooks/docmind"
                required
              />
            </label>
            <label>
              Descripción (opcional)
              <input
                type="text"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Notificación hacia sistema contable"
              />
            </label>
            <fieldset>
              <legend>Eventos suscritos</legend>
              {["document.completed", "document.failed"].map((ev) => (
                <label key={ev} className="inline-check">
                  <input
                    type="checkbox"
                    checked={events.includes(ev)}
                    onChange={(e) =>
                      setEvents((prev) =>
                        e.target.checked ? [...prev, ev] : prev.filter((x) => x !== ev),
                      )
                    }
                  />
                  <code>{ev}</code>
                </label>
              ))}
            </fieldset>

            {projects.length > 0 && (
              <fieldset>
                <legend>Limitar a proyectos (opcional)</legend>
                {projects.map((p) => (
                  <label key={p.id} className="inline-check">
                    <input
                      type="checkbox"
                      checked={selectedProjects.includes(p.id)}
                      onChange={(e) =>
                        setSelectedProjects((prev) =>
                          e.target.checked ? [...prev, p.id] : prev.filter((x) => x !== p.id),
                        )
                      }
                    />
                    <span>{p.name}</span>
                  </label>
                ))}
              </fieldset>
            )}

            <button type="submit" disabled={events.length === 0}>
              Crear webhook
            </button>
          </form>
        </section>

        <section className="panel stack">
          <div className="section-head">
            <h2>Webhooks configurados</h2>
            <Badge>{hooks.length}</Badge>
          </div>
          {hooks.length === 0 ? (
            <EmptyState
              title="Sin webhooks activos"
              description="Registra una URL externa para recibir notificaciones automáticas."
            />
          ) : (
            <ul className="clean-list">
              {hooks.map((h) => (
                <li key={h.id}>
                  <div>
                    <strong>{h.url}</strong>
                    <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                      {h.events.join(", ")}
                      {h.project_ids && h.project_ids.length > 0 ? ` · Proyectos: ${h.project_ids.length}` : ""}
                      {h.last_delivery_at ? ` · Última entrega: ${formatDateTimeCL(h.last_delivery_at)}` : ""}
                    </div>
                  </div>
                  <div className="toolbar">
                    <Badge tone={h.active ? "ok" : "neutral"}>{h.active ? "Activo" : "Inactivo"}</Badge>
                    <button
                      type="button"
                      className="btn-ghost btn-sm"
                      style={{ color: "var(--danger)" }}
                      onClick={() => void removeHook(h.id)}
                    >
                      Eliminar
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </AppShell>
  );
}

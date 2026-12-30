"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import RowMenu from "../../components/RowMenu";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { planFeatureMessage } from "../../lib/billing";
import { count } from "../../lib/fieldLabels";
import { formatDateCL, formatDateTimeCL } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import "./webhooks.css";

type WebhookRow = {
  id: string;
  url: string;
  description: string | null;
  events: string[];
  project_ids: string[] | null;
  active: boolean;
  last_delivery_at: string | null;
  /** HTTP status of the last notice; null when it never got an answer. */
  last_delivery_status: number | null;
};

type Project = { id: string; name: string };

const EVENTS: Array<{ id: string; label: string; short: string }> = [
  { id: "document.completed", label: "Se leyó un documento", short: "leídos" },
  { id: "document.failed", label: "Un documento no se pudo leer", short: "fallidos" },
];

const URL_ERRORS: Record<string, string> = {
  WEBHOOK_URL_MUST_BE_HTTPS: "La dirección tiene que empezar con https://.",
  WEBHOOK_URL_INVALID: "La dirección no puede llevar usuario ni contraseña.",
  WEBHOOK_URL_TOO_LONG: "La dirección es demasiado larga.",
  WEBHOOK_URL_UNRESOLVABLE: "No encontramos esa dirección en internet. Revisa que esté bien escrita.",
  WEBHOOK_URL_NOT_ALLOWED: "Esa dirección es de una red interna. Tiene que ser una que se pueda ver desde internet.",
};

/** What happened with the last notice. Only a 2xx answer counts as received. */
function lastNotice(h: WebhookRow): { text: string; failed: boolean } {
  if (!h.last_delivery_at) return { text: "Sin avisos todavía", failed: false };
  const status = Number(h.last_delivery_status);
  if (status >= 200 && status < 300) return { text: `Último aviso ${formatDateCL(h.last_delivery_at)}`, failed: false };
  return {
    text: `${status ? `Error ${status}` : "No contestó"} el ${formatDateTimeCL(h.last_delivery_at)}`,
    failed: true,
  };
}

export default function WebhooksPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [hooks, setHooks] = useState<WebhookRow[]>([]);
  const [loadState, setLoadState] = useState<"loading" | "ready" | "forbidden" | "failed">("loading");
  const [projects, setProjects] = useState<Project[]>([]);
  const [url, setUrl] = useState("");
  const [description, setDescription] = useState("");
  const [events, setEvents] = useState<string[]>(["document.completed"]);
  const [selectedProjects, setSelectedProjects] = useState<string[]>([]);
  const [signingSecret, setSigningSecret] = useState<string | null>(null);
  // What happened, shown beside the form or above the list, wherever the person was looking.
  const [notice, setNotice] = useState<{ at: "form" | "list"; text: string } | null>(null);
  const [error, setError] = useState<{ at: "form" | "list"; text: string } | null>(null);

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
    setLoadState(wRes.ok ? "ready" : wRes.status === 403 ? "forbidden" : "failed");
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
      const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
      setError({
        at: "form",
        text:
          planFeatureMessage(body.detail, "los webhooks") ??
          URL_ERRORS[String(body.detail)] ??
          (res.status === 403
            ? "Solo el dueño o un administrador puede crear conexiones."
            : "No se pudo crear la conexión. Revisa que la dirección sea https:// y prueba de nuevo."),
      });
      return;
    }
    const created = (await res.json()) as { signing_secret?: string };
    setSigningSecret(created.signing_secret ?? null);
    setNotice({ at: "form", text: "Conexión creada. Copia ahora su clave de firma: no se vuelve a mostrar." });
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
      setNotice({ at: "list", text: "Conexión eliminada." });
      await load();
    } else {
      setError({ at: "list", text: "No se pudo eliminar la conexión. Prueba de nuevo en un momento." });
    }
  }

  if (ready && !authenticated) {
    return (
      <div className="auth-shell">
        <div className="auth-card">
          <h1>Sesión requerida</h1>
          <p>Inicia sesión para ver tus conexiones.</p>
          <Link href="/login" className="btn">
            Iniciar sesión
          </Link>
        </div>
      </div>
    );
  }

  const projectNames = new Map(projects.map((p) => [p.id, p.name]));
  /** Every project is the usual case, so it goes without saying. */
  function scope(ids: string[] | null): string | null {
    if (!ids || ids.length === 0) return null;
    const names = ids.map((id) => projectNames.get(id));
    return names.every(Boolean) ? `Solo de ${names.join(", ")}` : `Solo de ${count(ids.length, "proyecto", "proyectos")}`;
  }

  const failure = (at: "form" | "list") =>
    error?.at === at && <AlertBanner tone="danger" role="alert">{error.text}</AlertBanner>;
  const answer = (at: "form" | "list") =>
    notice?.at === at && (
      <AlertBanner tone={signingSecret ? "warn" : "ok"}>
        {notice.text}
        {signingSecret && <code className="webhooks-secret">{signingSecret}</code>}
      </AlertBanner>
    );

  const newHook = (
    <form onSubmit={createHook}>
      <label>
        Dirección que recibe el aviso
        <input
          type="url"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder="https://sistema.tuempresa.cl/avisos"
          required
        />
      </label>
      <label>
        Para qué es (opcional)
        <input
          type="text"
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          placeholder="Sistema contable"
        />
      </label>
      <fieldset>
        <legend>Avisar cuando</legend>
        {EVENTS.map((ev) => (
          <label key={ev.id} className="inline-check">
            <input
              type="checkbox"
              checked={events.includes(ev.id)}
              onChange={(e) =>
                setEvents((prev) => (e.target.checked ? [...prev, ev.id] : prev.filter((x) => x !== ev.id)))
              }
            />
            <span>{ev.label}</span>
          </label>
        ))}
      </fieldset>

      {projects.length > 0 && (
        <details className="webhooks-fold">
          <summary>
            Solo de algunos proyectos{selectedProjects.length > 0 && ` (${selectedProjects.length})`}
          </summary>
          <fieldset>
            <legend className="sr-only">Solo de estos proyectos</legend>
            <p className="quiet">Si no marcas ninguno, avisamos de todos.</p>
            {projects.map((p) => (
              <label key={p.id} className="inline-check">
                <input
                  type="checkbox"
                  checked={selectedProjects.includes(p.id)}
                  onChange={(e) =>
                    setSelectedProjects((prev) => (e.target.checked ? [...prev, p.id] : prev.filter((x) => x !== p.id)))
                  }
                />
                <span>{p.name}</span>
              </label>
            ))}
          </fieldset>
        </details>
      )}

      {failure("form")}
      <button type="submit" disabled={events.length === 0}>
        Crear conexión
      </button>
    </form>
  );

  return (
    <AppShell current="webhooks" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader title="Conexiones" />

      {failure("list")}
      {answer("list")}

      {loadState === "forbidden" ? (
        <EmptyState
          title="Tu cuenta no puede ver las conexiones"
          description="Pídeselo al dueño o a un administrador de tu empresa."
        />
      ) : (
        <div className="stack">
          {loadState === "loading" && <p>Buscando las conexiones</p>}
          {loadState === "failed" && (
            <EmptyState
              title="No pudimos traer las conexiones"
              description="Puede ser la red. Prueba de nuevo."
              action={
                <button type="button" className="btn-secondary" onClick={() => void load()}>
                  Probar de nuevo
                </button>
              }
            />
          )}
          {loadState === "ready" && hooks.length > 0 && (
            <section aria-label="Conexiones creadas">
              <ul className="webhooks-list">
                {hooks.map((h) => {
                  const last = lastNotice(h);
                  const only = scope(h.project_ids);
                  return (
                    <li key={h.id}>
                      <div>
                        {h.description && <strong>{h.description}</strong>}
                        <span className="printed webhooks-url">{h.url}</span>
                      </div>
                      <div>
                        <span>
                          Documentos{" "}
                          {EVENTS.filter((ev) => h.events.includes(ev.id))
                            .map((ev) => ev.short)
                            .join(" y ")}
                        </span>
                        {only && <span className="quiet">{only}</span>}
                      </div>
                      <div>
                        {!h.active && <Badge>Pausada</Badge>}
                        {last.failed ? <Badge tone="warn">{last.text}</Badge> : <span className="quiet">{last.text}</span>}
                      </div>
                      <RowMenu label={`Opciones de ${h.description || h.url}`}>
                        <button
                          type="button"
                          className="btn-ghost btn-sm danger"
                          aria-label={`Eliminar la conexión con ${h.description || h.url}`}
                          onClick={() => void removeHook(h.id)}
                        >
                          Eliminar
                        </button>
                      </RowMenu>
                    </li>
                  );
                })}
              </ul>
            </section>
          )}

          <div className="webhooks-more">
            {answer("form")}
            {loadState !== "loading" &&
              (hooks.length > 0 ? (
                // Creating one closes the form: what is left to read is its signing secret, just above.
                <details className="webhooks-fold" key={signingSecret ?? "nueva"}>
                  <summary>Agregar otra conexión</summary>
                  {newHook}
                </details>
              ) : (
                <section className="webhooks-first">
                  <h2>Crear la primera conexión</h2>
                  <p>Le avisamos a otro sistema cada vez que se lee un documento.</p>
                  {newHook}
                </section>
              ))}

            <details className="webhooks-fold webhooks-tech">
              <summary>Para quien programa</summary>
              <p>Mandamos un POST con este JSON. No lleva los datos del documento, solo su identificador:</p>
              <pre>{`{
  "event": "document.completed",
  "data": { "document_id": "…" }
}`}</pre>
              <p>
                El evento es <code>document.completed</code> o <code>document.failed</code>, y también va en la cabecera{" "}
                <code>X-DocMind-Event</code>. Los avisos que manda una regla empiezan con <code>automation.</code> y traen
                los datos de esa regla.
              </p>
              <p>
                Para saber que el aviso es nuestro, calcula el HMAC-SHA256 del cuerpo tal como llegó, con la clave de firma
                de la conexión, y compáralo con la cabecera <code>X-DocMind-Signature</code>, que viene como{" "}
                <code>sha256=…</code>.
              </p>
              <p>
                La dirección tiene que ser <code>https://</code> y verse desde internet: las de redes internas se rechazan al
                crear la conexión y antes de cada aviso.
              </p>
            </details>
          </div>
        </div>
      )}
    </AppShell>
  );
}

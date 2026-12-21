"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { useWorkspace } from "../../lib/workspace";

type SchemaSummary = {
  id: string;
  name: string;
  description: string | null;
  active: boolean;
  versions?: Array<{ id: string; version: number; json_schema: Record<string, unknown> }>;
};

const DEFAULT_SCHEMA = JSON.stringify(
  {
    type: "object",
    required: ["rut_emisor", "folio", "monto_total"],
    properties: {
      rut_emisor: { type: "string", min_confidence: 0.85 },
      folio: { type: "string", min_confidence: 0.9 },
      fecha_emision: { type: "string", format: "date" },
      monto_total: { type: "number" },
    },
  },
  null,
  2,
);

export default function SchemasPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [schemas, setSchemas] = useState<SchemaSummary[]>([]);
  const [templates, setTemplates] = useState<Record<string, Record<string, unknown>>>({});
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [promptInstructions, setPromptInstructions] = useState("");
  const [jsonText, setJsonText] = useState(DEFAULT_SCHEMA);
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
    const [sRes, tRes] = await Promise.all([
      api(`/api/v1/schemas?organization_id=${orgId}`),
      api(`/api/v1/schemas/templates?organization_id=${orgId}`),
    ]);
    if (sRes.ok) {
      const list = (await sRes.json()) as SchemaSummary[];
      const enriched = await Promise.all(
        list.map(async (s) => {
          const vRes = await api(`/api/v1/schemas/${s.id}/versions?organization_id=${orgId}`);
          const versions = vRes.ok
            ? ((await vRes.json()) as Array<{ id: string; version: number; json_schema: Record<string, unknown> }>)
            : [];
          return { ...s, versions };
        }),
      );
      setSchemas(enriched);
    }
    if (tRes.ok) {
      const raw = (await tRes.json()) as
        | Array<{ code?: string; id?: string; json_schema?: Record<string, unknown> }>
        | { templates?: Record<string, Record<string, unknown>> };
      if (Array.isArray(raw)) {
        const mapped: Record<string, Record<string, unknown>> = {};
        for (const item of raw) {
          const key = item.code || item.id;
          if (key && item.json_schema) mapped[key] = item.json_schema;
        }
        setTemplates(mapped);
      } else {
        setTemplates(raw.templates ?? {});
      }
    }
  }, [orgId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function createSchema(e: FormEvent) {
    e.preventDefault();
    if (!orgId) return;
    setError(null);
    setNotice(null);
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(jsonText) as Record<string, unknown>;
    } catch {
      setError("El JSON del esquema no es válido.");
      return;
    }
    const q = new URLSearchParams({ organization_id: orgId, name: name.trim() });
    if (description.trim()) q.set("description", description.trim());
    if (promptInstructions.trim()) q.set("prompt_instructions", promptInstructions.trim());

    const res = await api(`/api/v1/schemas?${q.toString()}`, {
      method: "POST",
      body: JSON.stringify(parsed),
    });
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: string };
      setError(body.detail || "No se pudo guardar el esquema.");
      return;
    }
    setName("");
    setDescription("");
    setPromptInstructions("");
    setNotice("Esquema JSON creado con versión inicial v1.");
    await load();
  }

  async function publishNewVersion(schemaId: string, schemaName: string) {
    if (!orgId) return;
    setError(null);
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(jsonText) as Record<string, unknown>;
    } catch {
      setError("El JSON del editor no es válido para publicar una nueva versión.");
      return;
    }
    const res = await api(`/api/v1/schemas/${schemaId}/versions?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify(parsed),
    });
    if (!res.ok) {
      setError("No se pudo publicar la nueva versión.");
      return;
    }
    setNotice(`Nueva versión publicada en "${schemaName}".`);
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

  return (
    <AppShell current="schemas" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Extracción estructurada"
        title="Esquemas JSON y plantillas"
        description="Define campos obligatorios, reglas de confianza y versiones inmutables para facturas DTE chilenas, contratos o expedientes."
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
            <h2>Editor de esquema JSON</h2>
            {Object.keys(templates).length > 0 && (
              <div className="toolbar">
                {Object.entries(templates).map(([key, tpl]) => (
                  <button
                    key={key}
                    type="button"
                    className="btn-secondary btn-sm"
                    onClick={() => {
                      setName(key === "dte_cl" ? "DTE Factura Electrónica Chile" : `Plantilla ${key}`);
                      setJsonText(JSON.stringify(tpl, null, 2));
                    }}
                  >
                    Usar {key}
                  </button>
                ))}
              </div>
            )}
          </div>

          <form onSubmit={createSchema}>
            <label>
              Nombre del esquema
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Ej. Factura SII 2026"
                required
              />
            </label>
            <label>
              Descripción
              <input
                type="text"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Campos tributarios requeridos por contabilidad"
              />
            </label>
            <label>
              Reglas adicionales de extracción (opcional)
              <input
                type="text"
                value={promptInstructions}
                onChange={(e) => setPromptInstructions(e.target.value)}
                placeholder="Ej. Normalizar RUT chileno con dígito verificador"
              />
            </label>
            <label>
              Definición JSON Schema (type: &quot;object&quot;)
              <textarea
                rows={13}
                value={jsonText}
                onChange={(e) => setJsonText(e.target.value)}
                required
              />
            </label>
            <button type="submit">Crear esquema (v1)</button>
          </form>
        </section>

        <section className="panel stack">
          <div className="section-head">
            <h2>Esquemas registrados</h2>
            <Badge>{schemas.length}</Badge>
          </div>

          {schemas.length === 0 ? (
            <EmptyState
              title="Sin esquemas personalizados"
              description="Carga una plantilla (por ejemplo DTE Chile) o escribe tu propio esquema JSON."
            />
          ) : (
            <ul className="clean-list">
              {schemas.map((s) => (
                <li key={s.id} style={{ alignItems: "flex-start" }}>
                  <div>
                    <strong>{s.name}</strong>
                    {s.description && (
                      <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>{s.description}</div>
                    )}
                    <div className="chip-list" style={{ marginTop: 6 }}>
                      {(s.versions ?? []).map((v) => (
                        <button
                          key={v.id}
                          type="button"
                          className="btn-secondary btn-sm"
                          onClick={() => setJsonText(JSON.stringify(v.json_schema, null, 2))}
                        >
                          Cargar v{v.version}
                        </button>
                      ))}
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn-secondary btn-sm"
                    onClick={() => void publishNewVersion(s.id, s.name)}
                  >
                    Publicar nueva versión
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

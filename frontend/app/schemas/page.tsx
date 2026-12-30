"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import AppShell from "../../components/AppShell";
import SchemaFieldEditor from "../../components/SchemaFieldEditor";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import {
  modelToSchema,
  problemsByField,
  schemaToModel,
  starterModel,
  validateModel,
  type EditorField,
  type EditorModel,
  type ServerProblem,
} from "../../lib/schemaEditor";
import { useWorkspace } from "../../lib/workspace";

type SchemaVersion = { id: string; version: number; json_schema: Record<string, unknown> };
type SchemaSummary = {
  id: string;
  name: string;
  description: string | null;
  active: boolean;
  versions?: SchemaVersion[];
};
type DocRow = { id: string; filename: string; status: string | null };
type Issue = { field: string | null; rule: string; message: string };
type PreviewField = {
  name: string;
  value: unknown;
  normalized_value: unknown;
  normalization: string | null;
  confidence: number | null;
  review_threshold: number;
  issues: Issue[];
};
type PreviewDocument = {
  document_id: string;
  filename: string;
  run_id: string;
  fields: PreviewField[];
  missing: string[];
  document_issues: Issue[];
  requires_review: boolean;
};
type PreviewResponse = {
  valid: boolean;
  problems: ServerProblem[];
  strict_output: boolean;
  document: PreviewDocument | null;
};

const ERROR_TEXT: Record<string, string> = {
  SCHEMA_INVALID: "El servidor rechazó el esquema.",
  SCHEMA_NOT_FOUND: "El esquema ya no existe.",
  DOCUMENT_NOT_FOUND: "El documento no existe o no tienes acceso a él.",
  EXTRACTION_NOT_FOUND: "Ese documento todavía no tiene una extracción terminada.",
  FORBIDDEN: "No tienes permiso para esta acción en la organización.",
  PLAN_FEATURE_NOT_INCLUDED:
    "Tu plan incluye las plantillas tal como vienen, no campos a tu medida. Revisa los planes en Facturación.",
  RATE_LIMITED: "Demasiadas solicitudes; espera un momento.",
};

function show(value: unknown): string {
  if (value === null || value === undefined) return "—";
  return typeof value === "string" ? value : JSON.stringify(value);
}

async function errorText(res: Response, fallback: string): Promise<string> {
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  const detail = typeof body.detail === "string" ? body.detail : null;
  return (detail && ERROR_TEXT[detail]) || (detail ? `${fallback} (${detail})` : `${fallback} (HTTP ${res.status})`);
}

export default function SchemasPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [schemas, setSchemas] = useState<SchemaSummary[]>([]);
  const [templates, setTemplates] = useState<Record<string, Record<string, unknown>>>({});
  const [docs, setDocs] = useState<DocRow[]>([]);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [promptInstructions, setPromptInstructions] = useState("");
  const [mode, setMode] = useState<"visual" | "json">("visual");
  const [model, setModel] = useState<EditorModel>(() => starterModel());
  const [jsonText, setJsonText] = useState("");
  const [fieldErrors, setFieldErrors] = useState<Record<string, string[]>>({});
  const [generalErrors, setGeneralErrors] = useState<string[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [previewDocId, setPreviewDocId] = useState("");
  const [preview, setPreview] = useState<PreviewDocument | null>(null);
  const [strictOutput, setStrictOutput] = useState<boolean | null>(null);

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
    const [sRes, tRes, dRes] = await Promise.all([
      api(`/api/v1/schemas?organization_id=${orgId}`),
      api(`/api/v1/schemas/templates?organization_id=${orgId}`),
      api(`/api/v1/documents?organization_id=${orgId}`),
    ]);
    if (sRes.ok) {
      const list = (await sRes.json()) as SchemaSummary[];
      const enriched = await Promise.all(
        list.map(async (s) => {
          const vRes = await api(`/api/v1/schemas/${s.id}/versions?organization_id=${orgId}`);
          const versions = vRes.ok ? ((await vRes.json()) as SchemaVersion[]) : [];
          return { ...s, versions };
        }),
      );
      setSchemas(enriched);
    } else {
      setError(await errorText(sRes, "No se pudieron cargar los esquemas."));
    }
    if (tRes.ok) {
      const raw = (await tRes.json()) as Array<{ id?: string; json_schema?: Record<string, unknown> }>;
      const mapped: Record<string, Record<string, unknown>> = {};
      for (const item of Array.isArray(raw) ? raw : []) {
        if (item.id && item.json_schema) mapped[item.id] = item.json_schema;
      }
      setTemplates(mapped);
    }
    if (dRes.ok) setDocs((await dRes.json()) as DocRow[]);
  }, [orgId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const generated = useMemo(() => modelToSchema(model), [model]);

  function clearMessages() {
    setError(null);
    setNotice(null);
    setFieldErrors({});
    setGeneralErrors([]);
  }

  function loadSchema(schema: Record<string, unknown>) {
    clearMessages();
    setPreview(null);
    setStrictOutput(null);
    const next = schemaToModel(schema);
    setModel(next);
    setJsonText(JSON.stringify(schema, null, 2));
    if (next.fields.some((f) => f.kind === "custom")) {
      setNotice("Algunos campos usan JSON avanzado: se conservan tal cual y se editan en la pestaña JSON.");
    }
  }

  function switchMode(next: "visual" | "json") {
    if (next === mode) return;
    clearMessages();
    if (next === "json") {
      setJsonText(JSON.stringify(generated, null, 2));
      setMode("json");
      return;
    }
    try {
      setModel(schemaToModel(JSON.parse(jsonText)));
      setMode("visual");
    } catch {
      setError("El JSON no es válido: corrígelo antes de volver al editor visual.");
    }
  }

  /** El esquema actual, o null si hay errores (ya mostrados por campo). */
  function currentSchema(): Record<string, unknown> | null {
    if (mode === "json") {
      try {
        const parsed = JSON.parse(jsonText) as unknown;
        if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) throw new Error("not object");
        return parsed as Record<string, unknown>;
      } catch {
        setError("El JSON del esquema no es válido.");
        return null;
      }
    }
    const errors = validateModel(model);
    if (errors.length) {
      const byPath: Record<string, string[]> = {};
      const general: string[] = [];
      for (const e of errors) {
        if (e.path) (byPath[e.path] ??= []).push(e.message);
        else general.push(e.message);
      }
      setFieldErrors(byPath);
      setGeneralErrors(general);
      setError("Revisa los campos marcados.");
      return null;
    }
    return generated;
  }

  /** Revisión en el servidor (misma validación que al guardar); con documento, prueba contra su extracción. */
  async function checkOnServer(schema: Record<string, unknown>, documentId?: string): Promise<PreviewResponse | null> {
    const q = new URLSearchParams({ organization_id: orgId ?? "" });
    if (documentId) q.set("document_id", documentId);
    const res = await api(`/api/v1/schemas/preview?${q.toString()}`, {
      method: "POST",
      body: JSON.stringify(schema),
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo revisar el esquema en el servidor."));
      return null;
    }
    const body = (await res.json()) as PreviewResponse;
    setStrictOutput(body.valid ? body.strict_output : null);
    if (!body.valid) {
      const { byField, general } = problemsByField(body.problems);
      setFieldErrors(byField);
      setGeneralErrors(general);
      setError("El servidor rechazaría este esquema: revisa los campos marcados.");
    }
    return body;
  }

  /** Valida en el cliente y en el servidor; `action` corre solo si el servidor aceptaría el esquema. */
  async function runWithSchema(action: (schema: Record<string, unknown>) => Promise<void>, documentId?: string) {
    if (!orgId || busy) return;
    clearMessages();
    const schema = currentSchema();
    if (!schema) return;
    setBusy(true);
    try {
      const checked = await checkOnServer(schema, documentId);
      if (checked?.valid) {
        if (documentId) setPreview(checked.document);
        await action(schema);
      }
    } finally {
      setBusy(false);
    }
  }

  async function createSchema(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) {
      setError("Ponle un nombre al esquema.");
      return;
    }
    await runWithSchema(async (schema) => {
      const q = new URLSearchParams({ organization_id: orgId ?? "", name: name.trim() });
      if (description.trim()) q.set("description", description.trim());
      if (promptInstructions.trim()) q.set("prompt_instructions", promptInstructions.trim());
      const res = await api(`/api/v1/schemas?${q.toString()}`, { method: "POST", body: JSON.stringify(schema) });
      if (!res.ok) {
        setError(await errorText(res, "No se pudo guardar el esquema."));
        return;
      }
      setNotice(`Esquema "${name.trim()}" creado con su versión v1.`);
      setName("");
      setDescription("");
      setPromptInstructions("");
      await load();
    });
  }

  async function publishNewVersion(schemaId: string, schemaName: string) {
    await runWithSchema(async (schema) => {
      const q = new URLSearchParams({ organization_id: orgId ?? "" });
      if (promptInstructions.trim()) q.set("prompt_instructions", promptInstructions.trim());
      const res = await api(`/api/v1/schemas/${schemaId}/versions?${q.toString()}`, {
        method: "POST",
        body: JSON.stringify(schema),
      });
      if (!res.ok) {
        setError(await errorText(res, "No se pudo publicar la nueva versión."));
        return;
      }
      const body = (await res.json()) as { version?: number };
      setNotice(`Versión v${body.version ?? "?"} publicada en "${schemaName}".`);
      await load();
    });
  }

  async function validateOnly() {
    await runWithSchema(async () => {
      setNotice("El servidor aceptaría este esquema tal como está.");
    });
  }

  async function tryOnDocument() {
    if (!previewDocId) {
      setError("Elige un documento para probar.");
      return;
    }
    setPreview(null);
    await runWithSchema(async () => {}, previewDocId);
  }

  const errorsFor = useCallback((path: string) => fieldErrors[path] ?? [], [fieldErrors]);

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
        title="Esquemas y campos"
        description="Arma los campos a extraer sin escribir código: tipo, validación, confianza mínima y normalización. Cada cambio se guarda como una versión nueva."
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
      {generalErrors.length > 0 && (
        <AlertBanner tone="danger" role="alert">
          {generalErrors.join(" ")}
        </AlertBanner>
      )}
      {notice && (
        <div style={{ marginBottom: 14 }}>
          <AlertBanner tone="ok">{notice}</AlertBanner>
        </div>
      )}

      <div className="grid-2">
        <section className="panel stack">
          <div className="section-head">
            <h2>Editor de campos</h2>
            {Object.keys(templates).length > 0 && (
              <div className="toolbar">
                {Object.entries(templates).map(([key, tpl]) => (
                  <button
                    key={key}
                    type="button"
                    className="btn-secondary btn-sm"
                    onClick={() => {
                      setName(key === "dte_cl" ? "DTE Factura Electrónica Chile" : `Plantilla ${key}`);
                      loadSchema(tpl);
                    }}
                  >
                    Usar {key}
                  </button>
                ))}
              </div>
            )}
          </div>

          <form onSubmit={createSchema} className="stack">
            <label>
              Nombre del esquema
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Ej. Factura SII 2026"
                maxLength={160}
              />
            </label>
            <label>
              Descripción
              <input
                type="text"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Campos tributarios requeridos por contabilidad"
                maxLength={2000}
              />
            </label>
            <label>
              Reglas adicionales de extracción (opcional)
              <input
                type="text"
                value={promptInstructions}
                onChange={(e) => setPromptInstructions(e.target.value)}
                placeholder="Ej. Si el folio no aparece, deja el campo vacío"
                maxLength={4000}
              />
            </label>

            <div className="tabs" role="tablist" style={{ padding: "0 0 8px" }}>
              <button
                type="button"
                role="tab"
                aria-selected={mode === "visual"}
                className={mode === "visual" ? "active" : ""}
                onClick={() => switchMode("visual")}
              >
                Editor visual
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={mode === "json"}
                className={mode === "json" ? "active" : ""}
                onClick={() => switchMode("json")}
              >
                JSON avanzado
              </button>
            </div>

            {mode === "visual" ? (
              <SchemaFieldEditor
                fields={model.fields}
                onChange={(fields: EditorField[]) => setModel((m) => ({ ...m, fields }))}
                errorsFor={errorsFor}
              />
            ) : (
              <label>
                Definición JSON Schema (type: &quot;object&quot;)
                <textarea rows={16} value={jsonText} onChange={(e) => setJsonText(e.target.value)} spellCheck={false} />
              </label>
            )}

            <div className="toolbar">
              <button type="submit" disabled={busy}>
                Crear esquema (v1)
              </button>
              <button type="button" className="btn-secondary" disabled={busy} onClick={() => void validateOnly()}>
                Revisar en el servidor
              </button>
              {strictOutput !== null && (
                <Badge tone={strictOutput ? "ok" : "warn"}>
                  {strictOutput ? "Salida estricta" : "Salida no estricta"}
                </Badge>
              )}
            </div>
          </form>

          {mode === "visual" && (
            <details>
              <summary>Vista previa del JSON que se guardará</summary>
              <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", fontSize: 12 }}>{JSON.stringify(generated, null, 2)}</pre>
            </details>
          )}
        </section>

        <div className="stack">
          <section className="panel stack">
            <div className="section-head">
              <h2>Esquemas registrados</h2>
              <Badge>{schemas.length}</Badge>
            </div>

            {schemas.length === 0 ? (
              <EmptyState
                title="Sin esquemas personalizados"
                description="Carga una plantilla (por ejemplo DTE Chile) o arma tus campos en el editor."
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
                            onClick={() => loadSchema(v.json_schema)}
                          >
                            Cargar v{v.version}
                          </button>
                        ))}
                      </div>
                    </div>
                    <button
                      type="button"
                      className="btn-secondary btn-sm"
                      disabled={busy}
                      onClick={() => void publishNewVersion(s.id, s.name)}
                      title="Guarda lo que hay en el editor como una versión nueva de este esquema"
                    >
                      Publicar como nueva versión
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="panel stack">
            <div className="section-head">
              <h2>Probar con un documento</h2>
            </div>
            <p style={{ fontSize: 13, color: "var(--ink-secondary)", margin: 0 }}>
              Aplica el esquema del editor a la última extracción de un documento: muestra cómo quedaría cada valor
              normalizado y qué iría a revisión. No llama al modelo ni guarda nada.
            </p>
            {docs.length === 0 ? (
              <EmptyState title="Sin documentos" description="Sube y procesa un documento para probar el esquema." />
            ) : (
              <div className="toolbar" style={{ alignItems: "flex-end" }}>
                <label style={{ flex: 1, minWidth: 0 }}>
                  Documento
                  <select value={previewDocId} onChange={(e) => setPreviewDocId(e.target.value)}>
                    <option value="">Elige un documento</option>
                    {docs.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.filename}
                      </option>
                    ))}
                  </select>
                </label>
                <button type="button" disabled={busy || !previewDocId} onClick={() => void tryOnDocument()}>
                  Probar
                </button>
              </div>
            )}

            {preview && (
              <div className="stack" aria-live="polite">
                <div className="toolbar">
                  <strong>{preview.filename}</strong>
                  <Badge tone={preview.requires_review ? "warn" : "ok"}>
                    {preview.requires_review ? "Iría a revisión" : "Sin revisión"}
                  </Badge>
                </div>
                {preview.missing.length > 0 && (
                  <AlertBanner tone="warn">
                    Campos del esquema que esa extracción no trae: {preview.missing.join(", ")}. Reprocesa el
                    documento con el esquema guardado para extraerlos.
                  </AlertBanner>
                )}
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Campo</th>
                        <th>Valor del modelo</th>
                        <th>Normalizado</th>
                        <th>Confianza / mínimo</th>
                        <th>Problemas</th>
                      </tr>
                    </thead>
                    <tbody>
                      {preview.fields.map((f) => (
                        <tr key={f.name}>
                          <td>{f.name}</td>
                          <td>{show(f.value)}</td>
                          <td>{f.normalization ? show(f.normalized_value) : "—"}</td>
                          <td className="tabular">
                            {f.confidence === null ? "—" : f.confidence.toFixed(2)} / {f.review_threshold.toFixed(2)}
                          </td>
                          <td>
                            {f.issues.length === 0 ? (
                              <Badge tone="ok">OK</Badge>
                            ) : (
                              <ul style={{ margin: 0, paddingLeft: 16 }}>
                                {f.issues.map((i, n) => (
                                  <li key={n}>
                                    {i.rule}: {i.message}
                                  </li>
                                ))}
                              </ul>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {preview.document_issues.length > 0 && (
                  <ul style={{ margin: 0, paddingLeft: 16, fontSize: 13 }}>
                    {preview.document_issues.map((i, n) => (
                      <li key={n}>
                        {i.rule}: {i.message}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </section>
        </div>
      </div>
    </AppShell>
  );
}

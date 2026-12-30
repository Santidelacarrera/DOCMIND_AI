"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import AppShell from "../../components/AppShell";
import SchemaFieldEditor from "../../components/SchemaFieldEditor";
import RowMenu from "../../components/RowMenu";
import { AlertBanner, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { fieldLabel, toShown } from "../../lib/fieldLabels";
import { formatNumberCL } from "../../lib/format";
import {
  NAMELESS,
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
import "./schemas.css";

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
  SCHEMA_INVALID: "Hay algo en la lista que no se puede guardar.",
  SCHEMA_NOT_FOUND: "Esa lista ya no existe.",
  DOCUMENT_NOT_FOUND: "Ese documento no existe o no tienes acceso a él.",
  EXTRACTION_NOT_FOUND: "A ese documento todavía no se le sacan los datos. Espera a que esté listo o elige otro.",
  VALIDATION_UNAVAILABLE: "Hay muchas pruebas en este momento. Espera unos segundos y prueba de nuevo.",
  FORBIDDEN: "Tu rol no permite hacer esto. Pídeselo a un administrador.",
  PLAN_FEATURE_NOT_INCLUDED:
    "Tu plan incluye las plantillas tal como vienen, no datos a tu medida. Revisa los planes en Facturación.",
  RATE_LIMITED: "Son muchos intentos seguidos. Espera un momento y prueba de nuevo.",
};

const TEMPLATE_NAMES: Record<string, string> = {
  dte_cl: "Factura electrónica chilena",
  invoice: "Factura extranjera",
  receipt: "Comprobante o recibo",
  contract: "Contrato",
  policy: "Póliza de seguro",
};

// What the checks of app/validation.py mean. The message is only shown for a check without a phrase.
const ISSUE_TEXT: Record<string, string> = {
  low_confidence: "Lectura dudosa.",
  no_confidence: "No se sabe qué tan segura fue la lectura.",
  mandatory_review: "Este dato siempre lo confirma una persona.",
  cl_rut: "El dígito verificador del RUT no calza.",
  unexpected_field: "Este dato no está en la lista.",
  low_ocr_confidence: "La imagen se lee con dificultad.",
};

function issueText(issue: Issue): string {
  if (ISSUE_TEXT[issue.rule]) return ISSUE_TEXT[issue.rule];
  return issue.rule === "schema"
    ? `No cumple lo que pide la lista (${issue.message}).`
    : `${issue.rule}: ${issue.message}`;
}

function show(value: unknown): string {
  if (value === null || value === undefined) return "(vacío)";
  if (typeof value === "number") return formatNumberCL(value);
  return typeof value === "string" ? toShown(value) : JSON.stringify(value);
}

/** The data a saved version asks for, named the way people read them. */
function dataNames(schema: Record<string, unknown> | undefined): string {
  const props = schema?.properties;
  if (typeof props !== "object" || props === null) return "";
  return Object.entries(props as Record<string, unknown>)
    .map(([key, spec]) => {
      const title = (spec as { title?: unknown } | null)?.title;
      return typeof title === "string" && title ? title : fieldLabel(key);
    })
    .join(", ");
}

const percent = (n: number) => `${Math.round(n * 100)}%`;

async function errorText(res: Response, fallback: string): Promise<string> {
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  const detail = typeof body.detail === "string" ? body.detail : null;
  return (detail && ERROR_TEXT[detail]) || `${fallback} (${detail ?? `HTTP ${res.status}`})`;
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
  const [loaded, setLoaded] = useState(false);
  // The editor is out of sight until someone asks for it.
  const [editing, setEditing] = useState(false);
  const [arrivals, setArrivals] = useState(0);
  // What a new list starts from ("" is the short invoice); null when a saved one was opened.
  const [startFrom, setStartFrom] = useState<string | null>(null);
  // Where "Guardar" saves: "" is a new list; an id, the next version of that one.
  const [target, setTarget] = useState("");
  const editorRef = useRef<HTMLHeadingElement>(null);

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
      setError(await errorText(sRes, "No se pudieron cargar las listas."));
    }
    setLoaded(true);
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
      setNotice("Los datos definidos en JSON se conservan tal cual y se cambian editando el JSON.");
    }
  }

  /** Shows the editor with nothing left from the list that was there before. */
  function openEditor(schema: Record<string, unknown>, saveTo: string) {
    loadSchema(schema);
    setMode("visual");
    setTarget(saveTo);
    setStartFrom(saveTo ? null : "");
    setName("");
    setDescription("");
    setPromptInstructions("");
    setEditing(true);
    setArrivals((n) => n + 1);
  }

  /** Swaps what a new list starts from. A name already written stays. */
  function startFromTemplate(key: string) {
    const suggested = Object.values(TEMPLATE_NAMES);
    if (!name || suggested.includes(name)) setName(key ? (TEMPLATE_NAMES[key] ?? key) : "");
    setStartFrom(key);
    loadSchema(key ? templates[key] : modelToSchema(starterModel()));
  }

  useEffect(() => {
    if (arrivals === 0) return;
    editorRef.current?.scrollIntoView({ block: "start" });
    editorRef.current?.focus({ preventScroll: true });
  }, [arrivals]);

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
      setError("El JSON tiene un error. Corrígelo antes de volver al editor.");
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
        setError("El JSON tiene un error.");
        return null;
      }
    }
    const errors = validateModel(model);
    if (errors.length) {
      const byPath: Record<string, string[]> = {};
      const general: string[] = [];
      // A field without a name has an empty path: the editor marks its row all the same.
      const nameless = model.fields.some((f) => !f.name);
      for (const e of errors) {
        const list = e.path || (nameless && e.message === NAMELESS) ? (byPath[e.path] ??= []) : general;
        if (!list.includes(e.message)) list.push(e.message);
      }
      setFieldErrors(byPath);
      setGeneralErrors(general);
      setError("Hay datos por corregir: están marcados en rojo.");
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
      setError(await errorText(res, "No se pudo revisar la lista."));
      return null;
    }
    const body = (await res.json()) as PreviewResponse;
    setStrictOutput(body.valid ? body.strict_output : null);
    if (!body.valid) {
      const { byField, general } = problemsByField(body.problems);
      setFieldErrors(byField);
      setGeneralErrors(general);
      setError("Esta lista todavía no se puede guardar: corrige lo que está en rojo.");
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

  async function save(e: FormEvent) {
    e.preventDefault();
    const existing = schemas.find((s) => s.id === target);
    if (existing) await publishNewVersion(existing.id, existing.name);
    else await createSchema();
  }

  async function createSchema() {
    if (!name.trim()) {
      setError("Ponle un nombre a la lista.");
      return;
    }
    await runWithSchema(async (schema) => {
      const q = new URLSearchParams({ organization_id: orgId ?? "", name: name.trim() });
      if (description.trim()) q.set("description", description.trim());
      if (promptInstructions.trim()) q.set("prompt_instructions", promptInstructions.trim());
      const res = await api(`/api/v1/schemas?${q.toString()}`, { method: "POST", body: JSON.stringify(schema) });
      if (!res.ok) {
        setError(await errorText(res, "No se pudo guardar la lista."));
        return;
      }
      setNotice(`Lista "${name.trim()}" guardada. Si no eliges otra al subir, se usa esta.`);
      setEditing(false);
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
        setError(await errorText(res, "No se pudo guardar la versión nueva."));
        return;
      }
      const body = (await res.json()) as { version?: number };
      setNotice(`Versión ${body.version ?? "nueva"} de "${schemaName}" guardada. Las anteriores se conservan.`);
      setEditing(false);
      await load();
    });
  }

  async function validateOnly() {
    await runWithSchema(async () => {
      setNotice("La lista está bien: se puede guardar así.");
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

  const labelOf = (key: string) => model.fields.find((f) => f.name === key)?.label || fieldLabel(key);
  const saveTo = schemas.find((s) => s.id === target);

  return (
    <AppShell current="schemas" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        title="Datos a extraer"
        actions={
          schemas.length > 0 &&
          !editing && (
            <button type="button" onClick={() => openEditor(modelToSchema(starterModel()), "")}>
              Nueva lista
            </button>
          )
        }
      />

      <div className="schemas-messages">
        {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
        {generalErrors.length > 0 && (
          <AlertBanner tone="danger" role="alert">
            {generalErrors.join(" ")}
          </AlertBanner>
        )}
        {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}
      </div>

      <div className="stack">
        {/* One thing at a time: the lists, or the one that is open. */}
        {!editing && (
          <section className="stack" aria-label="Tus listas">
            {!loaded && <p className="quiet">Buscando tus listas</p>}
            {loaded && schemas.length === 0 && (
              <EmptyState
                title="Elige qué datos sacar"
                description="Mientras no tengas una lista, DocuMind saca los que reconoce."
                action={
                  <button type="button" onClick={() => openEditor(modelToSchema(starterModel()), "")}>
                    Nueva lista
                  </button>
                }
              />
            )}
            {schemas.length > 0 && (
              <ul className="clean-list schemas-list">
                {schemas.map((s) => (
                  <li key={s.id}>
                    <div>
                      <strong>{s.name}</strong>
                      <p>{dataNames(s.versions?.[0]?.json_schema)}</p>
                    </div>
                    {s.versions?.[0] && (
                      <button
                        type="button"
                        className="btn-secondary btn-sm"
                        aria-label={`Abrir ${s.name}`}
                        onClick={() => openEditor(s.versions![0].json_schema, s.id)}
                      >
                        Abrir
                      </button>
                    )}
                    {(s.versions?.length ?? 0) > 1 && (
                      <RowMenu label={`Versiones anteriores de ${s.name}`}>
                        {s.versions!.slice(1).map((v) => (
                          <button
                            key={v.id}
                            type="button"
                            className="btn-ghost"
                            aria-label={`Abrir la versión ${v.version} de ${s.name}`}
                            onClick={() => openEditor(v.json_schema, s.id)}
                          >
                            Abrir la versión {v.version}
                          </button>
                        ))}
                      </RowMenu>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}

        {editing && (
          <section className="panel stack" aria-labelledby="schemas-editor-title">
            <div className="section-head">
              <h2 id="schemas-editor-title" ref={editorRef} tabIndex={-1}>
                {saveTo ? saveTo.name : "Lista nueva"}
              </h2>
            </div>
            {saveTo?.description && <p>{saveTo.description}</p>}

            <form onSubmit={save} className="schemas-form">
              {!saveTo && (
                <div className="schemas-pair">
                  <label>
                    Nombre
                    <input
                      type="text"
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      placeholder="Factura de compra"
                      maxLength={160}
                    />
                  </label>
                  {startFrom !== null && Object.keys(templates).length > 0 && (
                    <label>
                      Partir de
                      <select value={startFrom} onChange={(e) => startFromTemplate(e.target.value)}>
                        <option value="">Lo básico de una factura</option>
                        {Object.keys(templates)
                          .sort((a, b) => Number(b === "dte_cl") - Number(a === "dte_cl"))
                          .map((key) => (
                            <option key={key} value={key}>
                              {TEMPLATE_NAMES[key] ?? key}
                            </option>
                          ))}
                      </select>
                    </label>
                  )}
                </div>
              )}

              {mode === "visual" ? (
                <SchemaFieldEditor
                  fields={model.fields}
                  onChange={(fields: EditorField[]) => setModel((m) => ({ ...m, fields }))}
                  errorsFor={errorsFor}
                />
              ) : (
                <label>
                  JSON Schema (type: &quot;object&quot;)
                  <textarea
                    className="schemas-json"
                    rows={18}
                    value={jsonText}
                    onChange={(e) => setJsonText(e.target.value)}
                    spellCheck={false}
                  />
                </label>
              )}
              {/* The visual editor shows these next to each field. */}
              {mode === "json" && Object.keys(fieldErrors).length > 0 && (
                <div className="error schemas-problems" role="alert">
                  {Object.entries(fieldErrors).map(([field, messages]) => (
                    <p key={field}>
                      {field}: {messages.join(" ")}
                    </p>
                  ))}
                </div>
              )}

              <details className="more-filters">
                <summary>Más opciones</summary>
                <div className="schemas-pair schemas-options">
                  {!saveTo && (
                    <label>
                      Para qué es
                      <input
                        type="text"
                        value={description}
                        onChange={(e) => setDescription(e.target.value)}
                        placeholder="Lo que pide contabilidad cada mes"
                        maxLength={2000}
                      />
                    </label>
                  )}
                  <label>
                    Algo más que deba saber al leer
                    <input
                      type="text"
                      value={promptInstructions}
                      onChange={(e) => setPromptInstructions(e.target.value)}
                      placeholder="Si el folio no aparece, deja el dato vacío"
                      maxLength={4000}
                    />
                  </label>
                  {schemas.length > 0 && (
                    <label>
                      Guardar como
                      <select value={target} onChange={(e) => setTarget(e.target.value)}>
                        <option value="">Una lista nueva</option>
                        {schemas.map((s) => (
                          <option key={s.id} value={s.id}>
                            Versión nueva de {s.name}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                </div>
                <button type="button" className="btn-ghost" disabled={busy} onClick={() => void validateOnly()}>
                  Revisar sin guardar
                </button>
              </details>

              <div className="toolbar">
                <button type="submit" disabled={busy}>
                  {saveTo ? "Guardar versión nueva" : "Guardar lista"}
                </button>
                <button type="button" className="btn-ghost" onClick={() => setEditing(false)}>
                  Cancelar
                </button>
              </div>
              {strictOutput !== null && (
                <p className="quiet" role="status">
                  {strictOutput
                    ? "Al leer se exige exactamente esta lista (salida estricta)."
                    : "Los datos definidos en JSON no se pueden exigir al leer (salida no estricta). Lo que no calce va a revisión."}
                </p>
              )}
            </form>

            <details className="more-filters">
              <summary>Probar con un documento</summary>
              <div className="stack schemas-test">
                <p>No lo lee de nuevo ni guarda nada.</p>
                {docs.length === 0 ? (
                  loaded && <p className="quiet">Primero sube un documento y espera a que esté listo.</p>
                ) : (
                  <div className="toolbar">
                    <select
                      aria-label="Documento para probar"
                      value={previewDocId}
                      onChange={(e) => setPreviewDocId(e.target.value)}
                    >
                      <option value="">Elige un documento</option>
                      {docs.map((d) => (
                        <option key={d.id} value={d.id}>
                          {d.filename}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className="btn-secondary"
                      disabled={busy || !previewDocId}
                      onClick={() => void tryOnDocument()}
                    >
                      Probar
                    </button>
                  </div>
                )}

                {preview && (
                  <div className="stack" aria-live="polite">
                    <p className="schemas-verdict">
                      <strong>{preview.filename}</strong>{" "}
                      {preview.requires_review ? <mark>quedaría por revisar</mark> : "pasaría sin revisión"}
                    </p>
                    {preview.missing.length > 0 && (
                      <AlertBanner tone="warn">
                        Nunca se le pidió: {preview.missing.map(labelOf).join(", ")}. Guarda la lista y léelo de nuevo con ella.
                      </AlertBanner>
                    )}
                    <ul className="clean-list schemas-preview">
                      {preview.fields.map((f) => (
                        <li key={f.name}>
                          <span>{labelOf(f.name)}</span>
                          <div>
                            <strong className="printed">{show(f.normalization ? f.normalized_value : f.value)}</strong>
                            {f.normalization && show(f.normalized_value) !== show(f.value) && (
                              <div className="quiet">
                                Se leyó <span className="printed">{show(f.value)}</span>
                              </div>
                            )}
                          </div>
                          <div>
                            {f.issues.map((i, n) => (
                              <div key={n}>
                                <mark>{issueText(i)}</mark>
                              </div>
                            ))}
                            {f.issues.length > 0 && f.confidence !== null && (
                              <span className="quiet">
                                Confianza {percent(f.confidence)}, mínimo {percent(f.review_threshold)}
                              </span>
                            )}
                          </div>
                        </li>
                      ))}
                    </ul>
                    {preview.document_issues.length > 0 && (
                      <ul>
                        {preview.document_issues.map((i, n) => (
                          <li key={n}>{issueText(i)}</li>
                        ))}
                      </ul>
                    )}
                  </div>
                )}
              </div>
            </details>

            <details className="more-filters schemas-advanced">
              <summary>Para quien conecta otros sistemas</summary>
              {mode === "visual" ? (
                <>
                  <button type="button" className="btn-secondary btn-sm" onClick={() => switchMode("json")}>
                    Editar el JSON
                  </button>
                  <pre tabIndex={0} role="region" aria-label="JSON que se va a guardar">
                    {JSON.stringify(generated, null, 2)}
                  </pre>
                </>
              ) : (
                <>
                  <button type="button" className="btn-secondary btn-sm" onClick={() => switchMode("visual")}>
                    Volver al editor
                  </button>
                </>
              )}
            </details>
          </section>
        )}
      </div>
    </AppShell>
  );
}

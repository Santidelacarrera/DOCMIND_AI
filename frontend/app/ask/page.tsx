"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { translateCategory } from "../../lib/format";
import {
  MAX_SCOPE_DOCUMENTS,
  MODE_OPTIONS,
  askErrorMessage,
  SCOPE_OPTIONS,
  citationHref,
  citationLabel,
  contradictionKindLabel,
  errorMessage,
  queryTarget,
  resultHeading,
  toggleDocument,
  validateRequest,
  type AskResponse,
  type Citation,
  type MultiDocMode,
  type MultiDocResponse,
  type ScopeKind,
  type ScopeState,
} from "../../lib/multidoc";
import { useWorkspace } from "../../lib/workspace";

type Project = { id: string; name: string };
type DocItem = { id: string; filename: string; project_id: string; category: string | null; tags: string[] };

function CitationQuote({ citation, index }: { citation: Citation; index?: number }) {
  return (
    <blockquote className="citation-quote">
      <div className="toolbar" style={{ justifyContent: "space-between", marginBottom: 4 }}>
        <Link href={citationHref(citation)} style={{ color: "var(--accent)", fontWeight: 600 }}>
          {citationLabel(citation)}
        </Link>
        {index !== undefined && <span>fragmento {index + 1}</span>}
      </div>
      <div>{citation.excerpt}</div>
    </blockquote>
  );
}

function AnswerView({ result }: { result: MultiDocResponse }) {
  if (!result.result) return null;
  return (
    <div className="stack">
      <p style={{ whiteSpace: "pre-wrap", color: "var(--ink-primary)" }}>{result.result.answer}</p>
      {result.result.citations.map((c, idx) => (
        <CitationQuote key={`${c.document_id}-${idx}`} citation={c} index={idx} />
      ))}
    </div>
  );
}

function CompareView({ result }: { result: MultiDocResponse }) {
  const columns = result.columns ?? [];
  return (
    <div style={{ overflowX: "auto" }}>
      <div
        style={{
          display: "grid",
          gridTemplateColumns: `repeat(${Math.max(columns.length, 1)}, minmax(240px, 1fr))`,
          gap: 16,
        }}
      >
        {columns.map((col) => (
          <article key={col.document_id} className="panel stack" style={{ margin: 0 }}>
            <div className="section-head">
              <h3 style={{ fontSize: 13.5 }}>{col.document}</h3>
              <Badge tone={col.abstained ? "warn" : "ok"}>{col.abstained ? "Sin evidencia" : "Con respaldo"}</Badge>
            </div>
            <p style={{ whiteSpace: "pre-wrap" }}>{col.answer}</p>
            {col.citations.map((c, idx) => (
              <CitationQuote key={`${col.document_id}-${idx}`} citation={c} />
            ))}
          </article>
        ))}
      </div>
    </div>
  );
}

function ContradictionsView({ result }: { result: MultiDocResponse }) {
  return (
    <div className="stack">
      {(result.contradictions ?? []).map((pair, idx) => (
        <article key={idx} className="panel stack" style={{ margin: 0 }}>
          <div className="section-head">
            <h3 style={{ fontSize: 13.5 }}>Contradicción {idx + 1}</h3>
            <Badge tone="warn">{contradictionKindLabel(pair.kind)} · revisar</Badge>
          </div>
          <div className="grid-2">
            {pair.sides.map((side, sideIdx) => (
              <div key={sideIdx} className="stack" style={{ gap: 6 }}>
                <strong style={{ fontSize: 12.5 }}>{side.citation.document}</strong>
                <CitationQuote citation={side.citation} />
              </div>
            ))}
          </div>
        </article>
      ))}
    </div>
  );
}

function ObligationsView({ result }: { result: MultiDocResponse }) {
  return (
    <div className="stack">
      {(result.obligations ?? []).map((doc) => (
        <div key={doc.document_id} className="stack" style={{ gap: 8 }}>
          <div className="section-head">
            <h3 style={{ fontSize: 13.5 }}>{doc.document}</h3>
            <Badge tone={doc.abstained ? "warn" : "ok"}>
              {doc.abstained ? "Sin obligaciones con evidencia" : `${doc.items.length} obligación(es)`}
            </Badge>
          </div>
          {doc.items.length > 0 && (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Obligación</th>
                    <th>Plazo</th>
                    <th>Responsable</th>
                    <th>Fuente</th>
                  </tr>
                </thead>
                <tbody>
                  {doc.items.map((item, idx) => (
                    <tr key={idx}>
                      <td>{item.text}</td>
                      <td>{item.deadline ?? "No indicado"}</td>
                      <td>{item.responsible ?? "No indicado"}</td>
                      <td>
                        <Link href={citationHref(item.citation)} style={{ color: "var(--accent)" }}>
                          {citationLabel(item.citation)}
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

/** La vista de /ask de siempre: respuesta, "Fuentes citadas" y cada fragmento con su enlace. */
function AskResultView({ result }: { result: AskResponse }) {
  return (
    <section className="panel stack" aria-live="polite">
      <div className="section-head">
        <h2>Respuesta fundamentada</h2>
        <Badge tone={result.abstained ? "warn" : "ok"}>
          {result.abstained ? "Evidencia insuficiente" : "Con respaldo documental"}
        </Badge>
      </div>
      <p style={{ whiteSpace: "pre-wrap", color: "var(--ink-primary)" }}>{result.answer}</p>

      {result.citations.length > 0 && (
        <div className="stack">
          <h3 style={{ fontSize: 13.5 }}>Fuentes citadas</h3>
          {result.citations.map((c, idx) => {
            const docName = c.document || c.filename || "Documento";
            const pageNum = c.page ?? c.page_number ?? 1;
            const quoteText = c.excerpt || c.snippet || "";
            return (
              <blockquote key={`${c.document_id}-${idx}`} className="citation-quote">
                <div className="toolbar" style={{ justifyContent: "space-between", marginBottom: 4 }}>
                  <Link
                    href={`/documents/${c.document_id}?page=${pageNum}`}
                    style={{ color: "var(--accent)", fontWeight: 600 }}
                  >
                    {docName}, p.{pageNum}
                  </Link>
                  <span>fragmento {idx + 1}</span>
                </div>
                <div>{quoteText}</div>
              </blockquote>
            );
          })}
        </div>
      )}
    </section>
  );
}

type Outcome = { endpoint: "ask"; data: AskResponse } | { endpoint: "multidoc"; data: MultiDocResponse };

function ResultView({ result }: { result: MultiDocResponse }) {
  if (result.mode === "answer") return <AnswerView result={result} />;
  if (result.mode === "compare") return <CompareView result={result} />;
  if (result.mode === "contradictions") return <ContradictionsView result={result} />;
  return <ObligationsView result={result} />;
}

export default function AskPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [question, setQuestion] = useState("");
  const [mode, setMode] = useState<MultiDocMode>("answer");
  const [scope, setScope] = useState<ScopeState>({
    kind: "organization",
    projectId: "",
    documentIds: [],
    tag: "",
    category: "",
  });
  const [projects, setProjects] = useState<Project[]>([]);
  const [docs, setDocs] = useState<DocItem[]>([]);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api("/api/v1/auth/me").then(async (res) => {
      if (res.ok) {
        const me = (await res.json()) as { email?: string };
        if (me.email) setUserEmail(me.email);
      }
    });
  }, []);

  useEffect(() => {
    if (!orgId) return;
    void Promise.all([
      api(`/api/v1/projects?organization_id=${orgId}`),
      api(`/api/v1/documents?organization_id=${orgId}`),
    ]).then(async ([p, d]) => {
      setProjects(p.ok ? ((await p.json()) as Project[]) : []);
      setDocs(d.ok ? ((await d.json()) as DocItem[]) : []);
      if (!p.ok || !d.ok) setError("No se pudieron cargar los proyectos o documentos para elegir el alcance.");
    });
  }, [orgId]);

  const categories = useMemo(
    () => Array.from(new Set(docs.map((d) => d.category).filter((c): c is string => Boolean(c)))).sort(),
    [docs],
  );
  const tags = useMemo(() => Array.from(new Set(docs.flatMap((d) => d.tags ?? []))).sort(), [docs]);
  const pickable = useMemo(
    () => (scope.projectId ? docs.filter((d) => d.project_id === scope.projectId) : docs),
    [docs, scope.projectId],
  );
  const blocker = validateRequest(question, mode, scope);

  const setScopeKind = (kind: ScopeKind) => setScope((s) => ({ ...s, kind }));

  const submit = useCallback(
    async (e: FormEvent) => {
      e.preventDefault();
      if (!orgId || blocker) return;
      setError(null);
      setBusy(true);
      try {
        const target = queryTarget(question, mode, scope);
        const res = await api(`${target.path}?organization_id=${orgId}`, {
          method: "POST",
          body: JSON.stringify(target.body),
        });
        if (!res.ok) {
          const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
          setOutcome(null);
          setError(target.endpoint === "ask" ? askErrorMessage(body.detail) : errorMessage(body.detail));
          return;
        }
        const data: unknown = await res.json();
        setOutcome(
          target.endpoint === "ask"
            ? { endpoint: "ask", data: data as AskResponse }
            : { endpoint: "multidoc", data: data as MultiDocResponse },
        );
      } catch {
        setError("No se pudo conectar con el servidor.");
      } finally {
        setBusy(false);
      }
    },
    [orgId, blocker, question, mode, scope],
  );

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

  const modeHint = MODE_OPTIONS.find((m) => m.value === mode)?.hint;
  // A comparison that abstains still shows its columns: each says which document had no evidence.
  const result = outcome?.endpoint === "multidoc" ? outcome.data : null;
  const showFindings = result !== null && (!result.abstained || result.mode === "compare");

  return (
    <AppShell current="assistant" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Consulta directa"
        title="Búsqueda y respuesta con citas"
        description="Pregunta sobre uno o varios documentos: respuesta, comparación, contradicciones u obligaciones. Cada afirmación lleva su cita."
        actions={
          <Link href="/assistant" className="btn">
            Ir a DocMind Assistant
          </Link>
        }
      />

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}

      <div className="stack">
        <section className="panel">
          <form onSubmit={submit} className="stack">
            <label>
              Pregunta sobre tus documentos
              <textarea
                rows={3}
                value={question}
                maxLength={500}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder="Ej. ¿Cuál es el plazo de pago y vigencia establecidos en el contrato?"
                required
              />
            </label>

            <div className="grid-2">
              <label>
                Modo
                <select value={mode} onChange={(e) => setMode(e.target.value as MultiDocMode)}>
                  {MODE_OPTIONS.map((m) => (
                    <option key={m.value} value={m.value}>
                      {m.label}
                    </option>
                  ))}
                </select>
                {modeHint && <small>{modeHint}</small>}
              </label>
              <label>
                Alcance
                <select value={scope.kind} onChange={(e) => setScopeKind(e.target.value as ScopeKind)}>
                  {SCOPE_OPTIONS.map((s) => (
                    <option key={s.value} value={s.value}>
                      {s.label}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            {(scope.kind === "project" || scope.kind === "documents") && (
              <label>
                Proyecto{scope.kind === "documents" ? " (opcional, filtra la lista)" : ""}
                <select
                  value={scope.projectId}
                  onChange={(e) => setScope((s) => ({ ...s, projectId: e.target.value, documentIds: [] }))}
                >
                  <option value="">{scope.kind === "project" ? "Elige un proyecto" : "Todos"}</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
            )}

            {scope.kind === "documents" && (
              <fieldset className="stack" style={{ gap: 6 }}>
                <legend>
                  Documentos ({scope.documentIds.length}/{MAX_SCOPE_DOCUMENTS})
                </legend>
                {pickable.length === 0 && <small>No hay documentos para elegir.</small>}
                <div style={{ maxHeight: 220, overflowY: "auto" }} className="stack">
                  {pickable.map((d) => (
                    <label key={d.id} style={{ display: "flex", gap: 8, alignItems: "center" }}>
                      <input
                        type="checkbox"
                        checked={scope.documentIds.includes(d.id)}
                        disabled={!scope.documentIds.includes(d.id) && scope.documentIds.length >= MAX_SCOPE_DOCUMENTS}
                        onChange={() => setScope((s) => ({ ...s, documentIds: toggleDocument(s.documentIds, d.id) }))}
                      />
                      {d.filename}
                    </label>
                  ))}
                </div>
              </fieldset>
            )}

            {scope.kind === "tag" && (
              <label>
                Etiqueta
                <input
                  list="multidoc-tags"
                  value={scope.tag}
                  maxLength={40}
                  onChange={(e) => setScope((s) => ({ ...s, tag: e.target.value }))}
                />
                <datalist id="multidoc-tags">
                  {tags.map((t) => (
                    <option key={t} value={t} />
                  ))}
                </datalist>
              </label>
            )}

            {scope.kind === "category" && (
              <label>
                Categoría
                <select value={scope.category} onChange={(e) => setScope((s) => ({ ...s, category: e.target.value }))}>
                  <option value="">Elige una categoría</option>
                  {categories.map((c) => (
                    <option key={c} value={c}>
                      {translateCategory(c)}
                    </option>
                  ))}
                </select>
              </label>
            )}

            <div className="toolbar">
              <button type="submit" disabled={busy || !orgId || Boolean(blocker)}>
                {busy ? "Consultando..." : "Consultar documentos"}
              </button>
              {blocker && question.trim().length >= 3 && <small>{blocker}</small>}
            </div>
          </form>
        </section>

        {outcome?.endpoint === "ask" && <AskResultView result={outcome.data} />}

        {result && (
          <section className="panel stack" aria-live="polite">
            <div className="section-head">
              <h2>{resultHeading(result.mode)}</h2>
              <Badge tone={result.abstained ? "warn" : "ok"}>
                {result.abstained ? "Evidencia insuficiente" : "Con respaldo documental"}
              </Badge>
            </div>
            {result.abstained && result.message && <p>{result.message}</p>}
            {showFindings && <ResultView result={result} />}
            {Boolean(result.dropped_claims) && (
              <small>
                Se descartaron {result.dropped_claims} afirmación(es) que no se pudieron verificar en los documentos.
              </small>
            )}
          </section>
        )}
      </div>
    </AppShell>
  );
}

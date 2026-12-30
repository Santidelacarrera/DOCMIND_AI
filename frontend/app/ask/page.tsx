"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { count, toShown } from "../../lib/fieldLabels";
import { translateCategory } from "../../lib/format";
import {
  MAX_SCOPE_DOCUMENTS,
  MODE_OPTIONS,
  askErrorMessage,
  SCOPE_OPTIONS,
  contradictionKindLabel,
  errorMessage,
  queryTarget,
  toggleDocument,
  validateRequest,
  type AskResponse,
  type MultiDocMode,
  type MultiDocResponse,
  type ScopeKind,
  type ScopeState,
} from "../../lib/multidoc";
import { useWorkspace } from "../../lib/workspace";
import Sources, { SourceLink, SourceSlip, type Source } from "../assistant/Sources";
import "../assistant/assistant.css";
import "./ask.css";

type Project = { id: string; name: string };
type DocItem = { id: string; filename: string; project_id: string; category: string | null; tags: string[] };

// What each kind of question gives back, in the order of MODE_OPTIONS.
const MODES: Record<MultiDocMode, { label: string; hint: string; heading: string }> = {
  answer: { label: "Una respuesta", hint: "Lo que dicen los documentos, todos juntos.", heading: "Respuesta" },
  compare: { label: "Comparar", hint: "Qué responde cada documento, lado a lado.", heading: "Documento por documento" },
  contradictions: {
    label: "Ver si se contradicen",
    hint: "Fechas, cifras o afirmaciones que no calzan entre sí.",
    heading: "Dónde se contradicen",
  },
  obligations: {
    label: "Sacar las obligaciones",
    hint: "Quién tiene que hacer qué, y hasta cuándo.",
    heading: "Obligaciones",
  },
};

const SCOPES: Record<ScopeKind, string> = {
  organization: "Todos los proyectos",
  project: "Un proyecto",
  documents: "Los documentos que elija",
  tag: "Los que tienen una etiqueta",
  category: "Un tipo de documento",
};

/** The result heading, with a mark when the documents were not enough to answer. */
function ResultHead({ heading, abstained }: { heading: string; abstained: boolean }) {
  return (
    <div className="section-head">
      <h2>{heading}</h2>
      {abstained && <Badge tone="warn">Sin respaldo suficiente</Badge>}
    </div>
  );
}

/** An answer beside the slips it came from. */
function AnswerView({ answer, citations }: { answer: string; citations: Source[] }) {
  return (
    <div className="assistant-answer">
      <div className="assistant-said">
        <p className="assistant-text">{answer}</p>
      </div>
      {citations.length > 0 && (
        <div>
          <h3 className="ask-sources-title">De dónde salió</h3>
          <Sources sources={citations} />
        </div>
      )}
    </div>
  );
}

function CompareView({ result }: { result: MultiDocResponse }) {
  return (
    <div className="ask-columns" tabIndex={0} role="region" aria-label="Respuesta de cada documento">
      {(result.columns ?? []).map((col) => (
        <article key={col.document_id}>
          <h3>{col.document}</h3>
          {col.abstained && <Badge tone="warn">Este no lo dice</Badge>}
          <p>{col.answer}</p>
          {col.citations.map((c, idx) => (
            <SourceSlip key={`${col.document_id}-${idx}`} source={c} />
          ))}
        </article>
      ))}
    </div>
  );
}

function ContradictionsView({ result }: { result: MultiDocResponse }) {
  return (
    <ol className="ask-clashes">
      {(result.contradictions ?? []).map((pair, idx) => (
        <li key={idx}>
          <h3>
            <mark>{contradictionKindLabel(pair.kind)}</mark>
          </h3>
          <p>Compara los dos papeles antes de decidir cuál vale.</p>
          <div className="ask-sides">
            {pair.sides.map((side, sideIdx) => (
              <SourceSlip key={sideIdx} source={side.citation} />
            ))}
          </div>
        </li>
      ))}
    </ol>
  );
}

function ObligationsView({ result }: { result: MultiDocResponse }) {
  return (
    <div className="stack">
      {(result.obligations ?? []).map((doc) => (
        <section key={doc.document_id} className="ask-duties" aria-label={doc.document}>
          <div className="section-head">
            <h3>{doc.document}</h3>
            <span className="quiet">
              {doc.abstained ? "No aparece ninguna con respaldo" : count(doc.items.length, "obligación", "obligaciones")}
            </span>
          </div>
          {doc.items.length > 0 && (
            <ul>
              {doc.items.map((item, idx) => (
                <li key={idx}>
                  <p>{item.text}</p>
                  <dl>
                    <div>
                      <dt>Plazo</dt>
                      <dd>{item.deadline ? <span className="printed">{toShown(item.deadline)}</span> : "No lo dice"}</dd>
                    </div>
                    <div>
                      <dt>Responsable</dt>
                      <dd>{item.responsible ?? "No lo dice"}</dd>
                    </div>
                    <div>
                      <dt>Dónde está</dt>
                      <dd>
                        <SourceLink source={item.citation} />
                      </dd>
                    </div>
                  </dl>
                </li>
              ))}
            </ul>
          )}
        </section>
      ))}
    </div>
  );
}

type Outcome = { endpoint: "ask"; data: AskResponse } | { endpoint: "multidoc"; data: MultiDocResponse };

function ResultView({ result }: { result: MultiDocResponse }) {
  if (result.mode === "answer") {
    return result.result ? <AnswerView answer={result.result.answer} citations={result.result.citations} /> : null;
  }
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
      if (!p.ok || !d.ok) setError("No se pudieron cargar tus proyectos o documentos. Recarga la página para elegir dónde buscar.");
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
        setError("No hubo conexión con el servidor. Prueba de nuevo.");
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
          <p>Entra a tu cuenta para preguntarles a tus documentos.</p>
          <Link href="/login" className="btn">
            Iniciar sesión
          </Link>
        </div>
      </div>
    );
  }

  // A comparison that abstains still shows its columns: each says which document had no evidence.
  const result = outcome?.endpoint === "multidoc" ? outcome.data : null;
  const showFindings = result !== null && (!result.abstained || result.mode === "compare");
  const needsScope = mode !== "answer" && scope.kind === "organization";

  return (
    <AppShell current="assistant" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        title="Consulta rápida"
        description="Una pregunta suelta, que no queda en una conversación. Para seguir preguntando sobre lo mismo, usa Preguntar."
        actions={
          <Link href="/assistant" className="btn btn-secondary">
            Ir a Preguntar
          </Link>
        }
      />

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}

      <div className="stack">
        <form onSubmit={submit} className="ask-form">
          <label className="ask-question">
            Pregunta sobre tus documentos
            <textarea
              rows={2}
              value={question}
              maxLength={500}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder="¿Con cuánto tiempo hay que avisar para no renovar?"
              required
            />
          </label>

          <fieldset className="ask-modes">
            <legend>Qué necesitas</legend>
            {MODE_OPTIONS.map((m) => (
              <label key={m.value} className="inline-check">
                <input
                  type="radio"
                  name="ask-mode"
                  value={m.value}
                  checked={mode === m.value}
                  onChange={() => setMode(m.value)}
                />
                <span>
                  <strong>{MODES[m.value].label}</strong>
                  <span className="quiet">{MODES[m.value].hint}</span>
                </span>
              </label>
            ))}
          </fieldset>

          <div className="ask-scope">
            <label>
              Dónde buscar
              <select value={scope.kind} onChange={(e) => setScopeKind(e.target.value as ScopeKind)}>
                {SCOPE_OPTIONS.map((s) => (
                  <option key={s.value} value={s.value}>
                    {SCOPES[s.value]}
                  </option>
                ))}
              </select>
            </label>

            {(scope.kind === "project" || scope.kind === "documents") && (
              <label>
                {scope.kind === "project" ? "Proyecto" : "Ver solo los de un proyecto"}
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
                Tipo de documento
                <select value={scope.category} onChange={(e) => setScope((s) => ({ ...s, category: e.target.value }))}>
                  <option value="">Elige un tipo</option>
                  {categories.map((c) => (
                    <option key={c} value={c}>
                      {translateCategory(c)}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>

          {scope.kind === "documents" && (
            <fieldset>
              <legend>
                Documentos elegidos: {scope.documentIds.length} de {MAX_SCOPE_DOCUMENTS} como máximo
              </legend>
              {pickable.length === 0 ? (
                <p>No hay documentos para elegir.</p>
              ) : (
                <div className="ask-picks">
                  {pickable.map((d) => (
                    <label key={d.id} className="inline-check">
                      <input
                        type="checkbox"
                        checked={scope.documentIds.includes(d.id)}
                        disabled={!scope.documentIds.includes(d.id) && scope.documentIds.length >= MAX_SCOPE_DOCUMENTS}
                        onChange={() => setScope((s) => ({ ...s, documentIds: toggleDocument(s.documentIds, d.id) }))}
                      />
                      <span>{d.filename}</span>
                    </label>
                  ))}
                </div>
              )}
            </fieldset>
          )}

          <div className="toolbar">
            <button type="submit" disabled={busy || !orgId || Boolean(blocker)}>
              {busy ? "Buscando en los documentos" : "Consultar documentos"}
            </button>
            {blocker && question.trim().length >= 3 && (
              <span>
                {needsScope ? "Para esto elige primero dónde buscar: un proyecto, una etiqueta, un tipo o documentos." : blocker}
              </span>
            )}
          </div>
        </form>

        {outcome?.endpoint === "ask" && (
          <section className="panel stack" aria-live="polite">
            <ResultHead heading={MODES.answer.heading} abstained={outcome.data.abstained} />
            <AnswerView answer={outcome.data.answer} citations={outcome.data.citations} />
          </section>
        )}

        {result && (
          <section className="panel stack" aria-live="polite">
            <ResultHead heading={MODES[result.mode].heading} abstained={result.abstained} />
            {result.abstained && result.message && <p>{result.message}</p>}
            {showFindings && <ResultView result={result} />}
            {Boolean(result.dropped_claims) && (
              <p className="quiet">
                {result.dropped_claims === 1
                  ? "Se dejó fuera una afirmación que no se pudo comprobar en los documentos."
                  : `Se dejaron fuera ${result.dropped_claims} afirmaciones que no se pudieron comprobar en los documentos.`}
              </p>
            )}
          </section>
        )}
      </div>
    </AppShell>
  );
}

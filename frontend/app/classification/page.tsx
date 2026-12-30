"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import AppShell from "../../components/AppShell";
import RowMenu from "../../components/RowMenu";
import { AlertBanner, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import {
  type ClassificationRule,
  draftFromRule,
  draftProblems,
  draftToBody,
  EMPTY_DRAFT,
  errorMessage,
  reasonLabel,
  type ReclassifyResponse,
  type ReviewPage,
  type RuleDraft,
  type RulesResponse,
  type TestResponse,
} from "../../lib/classification";
import { count } from "../../lib/fieldLabels";
import { formatNumberCL, translateCategory } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import ConfirmInRow from "../members/ConfirmInRow";
import "./classification.css";

type DocRow = { id: string; filename: string; category: string | null };

const REVIEW_PAGE = 25;

// Who decided the kind a document has today.
const DECIDED_BY: Record<string, string> = {
  builtin: "las reglas que trae DocuMind",
  org_rule: "una de tus reglas",
  manual: "una persona",
};

function decidedBy(source: string | null): string {
  return source ? (DECIDED_BY[source] ?? source) : "no se sabe quién lo decidió";
}

async function readJson(res: Response): Promise<unknown> {
  try {
    return await res.json();
  } catch {
    return null;
  }
}

export default function ClassificationPage() {
  const { orgs, orgId, role, ready, authenticated, selectOrg } = useWorkspace();
  const isAdmin = role === "OWNER" || role === "ADMIN";
  const [userEmail, setUserEmail] = useState("");
  const [rulesData, setRulesData] = useState<RulesResponse | null>(null);
  const [docs, setDocs] = useState<DocRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [draft, setDraft] = useState<RuleDraft>(EMPTY_DRAFT);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [formOpen, setFormOpen] = useState(false);
  const formRef = useRef<HTMLDetailsElement>(null);
  const [deleting, setDeleting] = useState<string | null>(null);

  const [testOpen, setTestOpen] = useState(false);
  const testRef = useRef<HTMLDetailsElement>(null);
  const [testDoc, setTestDoc] = useState("");
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<TestResponse | null>(null);

  const [review, setReview] = useState<ReviewPage | null>(null);
  const [reviewOffset, setReviewOffset] = useState(0);
  const [choices, setChoices] = useState<Record<string, string>>({});
  const [resolving, setResolving] = useState<string | null>(null);

  const [includeUnknown, setIncludeUnknown] = useState(false);
  const [reclassifying, setReclassifying] = useState(false);
  const [reclassResult, setReclassResult] = useState<ReclassifyResponse | null>(null);

  useEffect(() => {
    void api("/api/v1/auth/me").then(async (res) => {
      if (res.ok) {
        const me = (await res.json()) as { email?: string };
        if (me.email) setUserEmail(me.email);
      }
    });
  }, []);

  const loadRules = useCallback(async () => {
    if (!orgId) return;
    const res = await api(`/api/v1/classification/rules?organization_id=${orgId}`);
    if (!res.ok) {
      setError(errorMessage(res.status, await readJson(res), "No se pudieron cargar las reglas."));
      return;
    }
    setRulesData((await res.json()) as RulesResponse);
  }, [orgId]);

  const loadDocs = useCallback(async () => {
    if (!orgId) return;
    const res = await api(`/api/v1/documents?organization_id=${orgId}`);
    if (!res.ok) {
      setError(errorMessage(res.status, await readJson(res), "No se pudo cargar la lista de documentos."));
      return;
    }
    setDocs((await res.json()) as DocRow[]);
  }, [orgId]);

  const loadReview = useCallback(
    async (offset: number) => {
      if (!orgId) return;
      const res = await api(
        `/api/v1/classification/review?organization_id=${orgId}&limit=${REVIEW_PAGE}&offset=${offset}`,
      );
      if (!res.ok) {
        setError(errorMessage(res.status, await readJson(res), "No se pudieron cargar los documentos por confirmar."));
        return;
      }
      setReview((await res.json()) as ReviewPage);
      setReviewOffset(offset);
    },
    [orgId],
  );

  useEffect(() => {
    void Promise.resolve().then(() => Promise.all([loadRules(), loadDocs(), loadReview(0)]));
  }, [loadRules, loadDocs, loadReview]);

  const categoryOptions = useMemo(() => {
    const own = (rulesData?.rules ?? []).map((r) => r.category);
    return Array.from(new Set([...own, ...(rulesData?.builtin_categories ?? [])]));
  }, [rulesData]);

  function categoryName(category: string | null): string {
    const rule = rulesData?.rules.find((r) => r.category === category);
    return rule ? rule.label : translateCategory(category);
  }

  function resetDraft() {
    setDraft(EMPTY_DRAFT);
    setEditingId(null);
  }

  function editRule(rule: ClassificationRule) {
    setDraft(draftFromRule(rule));
    setEditingId(rule.id);
    setFormOpen(true);
    formRef.current?.scrollIntoView({ block: "start" });
    formRef.current?.querySelector("summary")?.focus({ preventScroll: true });
  }

  async function saveRule(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setNotice(null);
    const problems = draftProblems(draft, rulesData?.limits);
    if (problems.length) {
      setError(problems.join(" "));
      return;
    }
    setSaving(true);
    try {
      const url = editingId
        ? `/api/v1/classification/rules/${editingId}?organization_id=${orgId}`
        : `/api/v1/classification/rules?organization_id=${orgId}`;
      const res = await api(url, {
        method: editingId ? "PATCH" : "POST",
        body: JSON.stringify(draftToBody(draft)),
      });
      if (!res.ok) {
        setError(errorMessage(res.status, await readJson(res), "No se pudo guardar la regla."));
        return;
      }
      setNotice(editingId ? "Regla guardada." : draft.active ? "Regla creada. Vale para lo que subas desde ahora." : "Regla creada, por ahora apagada.");
      resetDraft();
      await loadRules();
    } finally {
      setSaving(false);
    }
  }

  async function toggleRule(rule: ClassificationRule) {
    setError(null);
    const res = await api(`/api/v1/classification/rules/${rule.id}?organization_id=${orgId}`, {
      method: "PATCH",
      body: JSON.stringify({ active: !rule.active }),
    });
    if (!res.ok) {
      setError(errorMessage(res.status, await readJson(res), "No se pudo cambiar la regla."));
      return;
    }
    await loadRules();
  }

  /** Null when it worked, or why it did not. */
  async function deleteRule(rule: ClassificationRule): Promise<string | null> {
    setError(null);
    setNotice(null);
    const res = await api(`/api/v1/classification/rules/${rule.id}?organization_id=${orgId}`, { method: "DELETE" });
    if (!res.ok) return errorMessage(res.status, await readJson(res), "No se pudo borrar la regla.");
    if (editingId === rule.id) resetDraft();
    setDeleting(null);
    setNotice("Regla borrada.");
    await loadRules();
    return null;
  }

  /** From the form to the place where a document is chosen to try it. */
  function goToTest() {
    setTestOpen(true);
    testRef.current?.scrollIntoView({ block: "start" });
    testRef.current?.querySelector("summary")?.focus({ preventScroll: true });
  }

  async function runTest(withDraft: boolean) {
    if (!testDoc) {
      setError("Elige un documento para probar.");
      return;
    }
    setError(null);
    setTesting(true);
    setTestResult(null);
    try {
      const body: Record<string, unknown> = { document_id: testDoc };
      if (withDraft) {
        const problems = draftProblems(draft, rulesData?.limits).filter((p) => !p.includes("nombre del tipo"));
        if (problems.length) {
          setError(problems.join(" "));
          return;
        }
        const ruleBody = draftToBody(draft);
        body.rule = {
          category: ruleBody.category,
          label: ruleBody.label,
          keywords: ruleBody.keywords,
          min_hits: ruleBody.min_hits,
          priority: ruleBody.priority,
          rule_id: editingId,
        };
      }
      const res = await api(`/api/v1/classification/test?organization_id=${orgId}`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      if (!res.ok) {
        setError(errorMessage(res.status, await readJson(res), "No se pudo probar la clasificación."));
        return;
      }
      setTestResult((await res.json()) as TestResponse);
    } finally {
      setTesting(false);
    }
  }

  async function resolve(documentId: string, category: string) {
    setError(null);
    setResolving(documentId);
    try {
      const res = await api(`/api/v1/classification/review/${documentId}?organization_id=${orgId}`, {
        method: "POST",
        body: JSON.stringify({ category }),
      });
      if (!res.ok) {
        setError(errorMessage(res.status, await readJson(res), "No se pudo guardar el tipo."));
        return;
      }
      setNotice("Tipo confirmado. DocuMind no lo va a cambiar.");
      await loadReview(reviewOffset);
    } finally {
      setResolving(null);
    }
  }

  async function reclassify(offset: number) {
    setError(null);
    setReclassifying(true);
    try {
      const res = await api(`/api/v1/classification/reclassify?organization_id=${orgId}`, {
        method: "POST",
        body: JSON.stringify({ offset, include_unknown_source: includeUnknown }),
      });
      if (!res.ok) {
        setError(errorMessage(res.status, await readJson(res), "No se pudieron volver a clasificar los documentos."));
        return;
      }
      setReclassResult((await res.json()) as ReclassifyResponse);
      await loadReview(0);
    } finally {
      setReclassifying(false);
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

  const rules = rulesData?.rules ?? [];
  const waiting = review?.total ?? 0;
  const proposed = testResult?.proposed_rule;

  return (
    <AppShell current="classification" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader title="Clasificación" />

      <div className="classification-messages">
        {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
        {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}
      </div>

      <div className="stack">
        <section className="stack" aria-labelledby="classification-review-title">
          <h2 id="classification-review-title">
            {!review
              ? "Buscando los documentos dudosos"
              : waiting > 0
                ? `${count(waiting, "documento", "documentos")} por confirmar`
                : "Nada por confirmar"}
          </h2>
          {review && review.items.length > 0 && (
            <>
              <ul className="clean-list classification-review">
                {review.items.map((item) => {
                  const chosen = choices[item.document_id] ?? item.category ?? "";
                  return (
                    <li key={item.document_id}>
                      <Link href={`/documents/${item.document_id}`}>{item.filename}</Link>
                      <select
                        aria-label={`Tipo de ${item.filename}`}
                        className={chosen === (item.category ?? "") ? "doubt" : undefined}
                        value={chosen}
                        onChange={(e) => setChoices({ ...choices, [item.document_id]: e.target.value })}
                      >
                        {!chosen && <option value="">Elige un tipo</option>}
                        {!categoryOptions.includes(chosen) && chosen && <option value={chosen}>{chosen}</option>}
                        {categoryOptions.map((c) => (
                          <option key={c} value={c}>
                            {c === "general" && item.category === "general"
                              ? "General (no se reconoció)"
                              : categoryName(c)}
                          </option>
                        ))}
                      </select>
                      <button
                        type="button"
                        className={chosen === item.category ? "btn-secondary" : undefined}
                        disabled={!chosen || resolving === item.document_id}
                        onClick={() => void resolve(item.document_id, chosen)}
                      >
                        {chosen === item.category ? "Está bien" : "Cambiar"}
                      </button>
                    </li>
                  );
                })}
              </ul>
              {waiting > REVIEW_PAGE && (
                <div className="toolbar">
                  <button
                    type="button"
                    className="btn-ghost btn-sm"
                    disabled={reviewOffset === 0}
                    onClick={() => void loadReview(Math.max(0, reviewOffset - REVIEW_PAGE))}
                  >
                    Anteriores
                  </button>
                  <button
                    type="button"
                    className="btn-ghost btn-sm"
                    disabled={review.next_offset === null}
                    onClick={() => void loadReview(review.next_offset ?? 0)}
                  >
                    Siguientes
                  </button>
                </div>
              )}
            </>
          )}
        </section>

        <div className="classification-folds">
          <details>
            <summary>
              Tus reglas{rules.length > 0 && ` (${formatNumberCL(rules.length)})`}
            </summary>
            <p>
              Buscan palabras en el nombre del archivo y en las primeras 5 páginas. Nunca cambian el tipo que eligió una
              persona.
            </p>
            {rules.length > 0 && (
              <ul className="clean-list classification-rules">
                {rules.map((r) => (
                  <li key={r.id} className={r.active ? undefined : "off"}>
                    <div>
                      <strong>{r.label}</strong>
                      {!r.active && <span className="quiet"> (apagada)</span>}
                      <p>
                        {r.keywords.length === 1
                          ? ""
                          : r.min_hits >= r.keywords.length
                            ? "Todas: "
                            : r.min_hits === 1
                              ? "Alguna: "
                              : `Al menos ${r.min_hits}: `}
                        {r.keywords.map((k, i) => (
                          <span key={k}>
                            {i > 0 && ", "}
                            <span className="printed">«{k}»</span>
                          </span>
                        ))}
                        {r.priority !== 0 && <span className="quiet">. Prioridad {r.priority}</span>}
                      </p>
                    </div>
                    {isAdmin && (
                      <RowMenu label={`Opciones de la regla ${r.label}`}>
                        <button type="button" className="btn-ghost" aria-label={`Editar la regla ${r.label}`} onClick={() => editRule(r)}>
                          Editar
                        </button>
                        <button
                          type="button"
                          className="btn-ghost"
                          aria-label={`${r.active ? "Apagar" : "Encender"} la regla ${r.label}`}
                          onClick={() => void toggleRule(r)}
                        >
                          {r.active ? "Apagar" : "Encender"}
                        </button>
                        <button
                          type="button"
                          className="btn-ghost danger"
                          aria-label={`Borrar la regla ${r.label}`}
                          onClick={() => setDeleting(r.id)}
                        >
                          Borrar
                        </button>
                      </RowMenu>
                    )}
                    {deleting === r.id && (
                      <ConfirmInRow
                        question="¿Borrar esta regla? Los documentos que ya clasificó se quedan como están."
                        action="Borrar"
                        onConfirm={() => deleteRule(r)}
                        onCancel={() => setDeleting(null)}
                      />
                    )}
                  </li>
                ))}
              </ul>
            )}

            <details
              ref={formRef}
              className="classification-more"
              open={formOpen}
              onToggle={(e) => setFormOpen(e.currentTarget.open)}
            >
              <summary>
                {editingId ? `Cambiar la regla «${draft.label}»` : isAdmin ? "Crear una regla" : "Probar una regla sin guardarla"}
              </summary>
              <form onSubmit={(e) => void saveRule(e)} className="classification-form">
                {!isAdmin && (
                  <p>Puedes escribir una y probarla. Solo un administrador puede guardarla.</p>
                )}
                <div className="classification-pair">
                  <label>
                    Nombre del tipo
                    <input
                      type="text"
                      value={draft.label}
                      maxLength={120}
                      placeholder="Orden de compra"
                      onChange={(e) => setDraft({ ...draft, label: e.target.value })}
                    />
                  </label>
                  <label>
                    Código, sin espacios ni tildes
                    <input
                      type="text"
                      value={draft.category}
                      maxLength={64}
                      placeholder="orden_compra"
                      spellCheck={false}
                      onChange={(e) => setDraft({ ...draft, category: e.target.value })}
                    />
                  </label>
                </div>
                <label>
                  Palabras o frases, una por línea
                  <textarea
                    rows={4}
                    value={draft.keywordsText}
                    placeholder={"orden de compra\nplazo de entrega"}
                    onChange={(e) => setDraft({ ...draft, keywordsText: e.target.value })}
                  />
                </label>
                <div className="classification-pair">
                  <label>
                    Cuántas tienen que aparecer
                    <input
                      type="number"
                      min={1}
                      max={20}
                      value={draft.min_hits}
                      onChange={(e) => setDraft({ ...draft, min_hits: Number(e.target.value) })}
                    />
                  </label>
                  <label>
                    Prioridad si empata, de -100 a 100
                    <input
                      type="number"
                      min={-100}
                      max={100}
                      value={draft.priority}
                      onChange={(e) => setDraft({ ...draft, priority: Number(e.target.value) })}
                    />
                  </label>
                </div>
                <label className="inline-check">
                  <input
                    type="checkbox"
                    checked={draft.active}
                    onChange={(e) => setDraft({ ...draft, active: e.target.checked })}
                  />
                  Usarla desde ahora
                </label>
                <div className="toolbar">
                  {isAdmin && (
                    <button type="submit" disabled={saving}>
                      {saving ? "Guardando" : editingId ? "Guardar cambios" : "Crear regla"}
                    </button>
                  )}
                  <button type="button" className={isAdmin ? "btn-ghost" : undefined} onClick={goToTest}>
                    Probarla
                  </button>
                  {editingId && (
                    <button type="button" className="btn-ghost" onClick={resetDraft}>
                      Cancelar
                    </button>
                  )}
                </div>
              </form>
            </details>
          </details>

          <details ref={testRef} open={testOpen} onToggle={(e) => setTestOpen(e.currentTarget.open)}>
            <summary>Probar con un documento</summary>
            <div className="toolbar classification-test">
              <select aria-label="Documento a probar" value={testDoc} onChange={(e) => setTestDoc(e.target.value)}>
                <option value="">Elige un documento</option>
                {docs.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.filename}
                  </option>
                ))}
              </select>
              <button type="button" className="btn-secondary" disabled={testing} onClick={() => void runTest(false)}>
                {formOpen ? "Con las reglas de hoy" : "Probar"}
              </button>
              {formOpen && (
                <button type="button" className="btn-secondary" disabled={testing} onClick={() => void runTest(true)}>
                  Con la que estás escribiendo
                </button>
              )}
            </div>
            {testResult && (
              <div className="card stack" role="status">
                <p>
                  <strong>{testResult.filename}</strong> quedaría como{" "}
                  {testResult.result.needs_review ? (
                    <mark>{categoryName(testResult.result.category)}</mark>
                  ) : (
                    <strong>{categoryName(testResult.result.category)}</strong>
                  )}
                  . {reasonLabel(testResult.result.reason)} No se guardó nada.
                </p>
                {proposed && (
                  <p>
                    La que estás escribiendo encontró {count(proposed.hits, "palabra", "palabras")} y necesita{" "}
                    {proposed.min_hits}
                    {proposed.matched_keywords.length ? ` («${proposed.matched_keywords.join("», «")}»)` : ""}.{" "}
                    {proposed.wins ? "Sería la que decide." : "No sería la que decide."}
                  </p>
                )}
                {testResult.manual_kept && <p>Su tipo lo eligió una persona, así que no va a cambiar.</p>}
                <details>
                  <summary>Por qué</summary>
                  <p>
                    {testResult.result.matched_keywords.length
                      ? `Encontró «${testResult.result.matched_keywords.join("», «")}»`
                      : "No encontró ninguna de las palabras"}{" "}
                    en {count(testResult.pages_looked_at, "página", "páginas")}.
                  </p>
                  <p>
                    Hoy está como {categoryName(testResult.current.category)} ({decidedBy(testResult.current.source)}).
                  </p>
                  {testResult.result.candidates.length > 1 && (
                    <>
                      <p>Calzaron varias de tus reglas:</p>
                      <ol className="classification-candidates">
                        {testResult.result.candidates.map((c) => (
                          <li key={c.category}>
                            {c.label || c.category}: {count(c.hits, "palabra", "palabras")} («{c.matched_keywords.join("», «")}»),
                            prioridad {c.priority}
                          </li>
                        ))}
                      </ol>
                    </>
                  )}
                </details>
              </div>
            )}
          </details>

          {isAdmin && (
            <details>
              <summary>Volver a clasificar lo ya leído</summary>
              <p>Usa las reglas de hoy, hasta 2.000 documentos por vez. No toca los tipos que eligió una persona.</p>
              <label className="inline-check">
                <input type="checkbox" checked={includeUnknown} onChange={(e) => setIncludeUnknown(e.target.checked)} />
                <span>
                  Incluir los antiguos sin registro de quién eligió el tipo: pudo ser una persona
                </span>
              </label>
              <div className="toolbar">
                <button type="button" className="btn-secondary" disabled={reclassifying} onClick={() => void reclassify(0)}>
                  {reclassifying ? "Clasificando" : "Volver a clasificar"}
                </button>
                {reclassResult?.has_more && reclassResult.next_offset !== null && (
                  <button
                    type="button"
                    disabled={reclassifying}
                    onClick={() => void reclassify(reclassResult.next_offset ?? 0)}
                  >
                    Seguir con los que faltan
                  </button>
                )}
              </div>
              {reclassResult && (
                <div className="card" role="status">
                  <strong>
                    {count(reclassResult.changed, "documento cambió", "documentos cambiaron")} de tipo, de{" "}
                    {formatNumberCL(reclassResult.processed)} revisados.
                  </strong>
                  <ul className="classification-tally">
                    {reclassResult.needs_review > 0 && (
                      <li>{count(reclassResult.needs_review, "quedó", "quedaron")} por confirmar</li>
                    )}
                    {reclassResult.skipped_unprocessed > 0 && (
                      <li>{count(reclassResult.skipped_unprocessed, "todavía no se lee", "todavía no se leen")}</li>
                    )}
                    {reclassResult.skipped_unknown_source > 0 && (
                      <li>
                        {count(reclassResult.skipped_unknown_source, "antiguo quedó", "antiguos quedaron")} igual: no se sabe
                        quién eligió su tipo
                      </li>
                    )}
                    {reclassResult.skipped_approval_flow > 0 && (
                      <li>
                        {count(reclassResult.skipped_approval_flow, "quedó igual: está", "quedaron igual: están")}{" "}
                        en un flujo de aprobación
                      </li>
                    )}
                  </ul>
                  {reclassResult.has_more && <p>Quedan más documentos.</p>}
                </div>
              )}
            </details>
          )}
        </div>
      </div>
    </AppShell>
  );
}

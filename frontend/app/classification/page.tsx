"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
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
  sourceLabel,
  type TestResponse,
} from "../../lib/classification";
import { formatDateTimeCL, formatNumberCL, translateCategory } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";

type DocRow = { id: string; filename: string; category: string | null };

const REVIEW_PAGE = 25;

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
        setError(errorMessage(res.status, await readJson(res), "No se pudo cargar la bandeja de clasificación."));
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
      setNotice(editingId ? "Regla actualizada." : "Regla creada.");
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
      setError(errorMessage(res.status, await readJson(res), "No se pudo cambiar el estado de la regla."));
      return;
    }
    await loadRules();
  }

  async function deleteRule(rule: ClassificationRule) {
    if (!window.confirm(`¿Borrar la regla "${rule.label}"? Los documentos ya clasificados conservan su categoría.`)) {
      return;
    }
    setError(null);
    const res = await api(`/api/v1/classification/rules/${rule.id}?organization_id=${orgId}`, { method: "DELETE" });
    if (!res.ok) {
      setError(errorMessage(res.status, await readJson(res), "No se pudo borrar la regla."));
      return;
    }
    if (editingId === rule.id) resetDraft();
    setNotice("Regla borrada.");
    await loadRules();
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
        const problems = draftProblems(draft, rulesData?.limits).filter((p) => !p.includes("nombre visible"));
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
        setError(errorMessage(res.status, await readJson(res), "No se pudo guardar la categoría."));
        return;
      }
      setNotice("Categoría guardada como elección manual.");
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
        setError(errorMessage(res.status, await readJson(res), "No se pudo reclasificar."));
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

  return (
    <AppShell current="classification" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Organización"
        title="Clasificación de documentos"
        description="Reglas propias de la empresa por palabras clave (nombre del archivo y primeras 5 páginas). Si ninguna regla alcanza su mínimo, se usan las reglas base. Las categorías elegidas a mano nunca se reemplazan."
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
      {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}

      <div className="grid-2">
        <section className="panel stack">
          <div className="section-head">
            <h2>Reglas de la empresa</h2>
            <Badge tone="accent">
              {formatNumberCL(rules.length)} / {formatNumberCL(rulesData?.limits.max_rules ?? 100)}
            </Badge>
          </div>
          {rules.length === 0 ? (
            <EmptyState
              title="Sin reglas propias"
              description="Los documentos se clasifican con las reglas base (factura, contrato, póliza, etc.)."
            />
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Categoría</th>
                    <th>Palabras clave</th>
                    <th>Mínimo</th>
                    <th>Prioridad</th>
                    <th>Estado</th>
                    {isAdmin && <th>Acciones</th>}
                  </tr>
                </thead>
                <tbody>
                  {rules.map((r) => (
                    <tr key={r.id}>
                      <td>
                        <strong>{r.label}</strong>
                        <div style={{ fontSize: 12, color: "var(--muted)" }}>{r.category}</div>
                      </td>
                      <td>
                        <div className="chip-list">
                          {r.keywords.map((k) => (
                            <span key={k} className="badge">
                              {k}
                            </span>
                          ))}
                        </div>
                      </td>
                      <td className="tabular">{r.min_hits}</td>
                      <td className="tabular">{r.priority}</td>
                      <td>
                        <Badge tone={r.active ? "ok" : "neutral"}>{r.active ? "Activa" : "Inactiva"}</Badge>
                      </td>
                      {isAdmin && (
                        <td>
                          <div className="toolbar">
                            <button
                              type="button"
                              className="btn-secondary btn-sm"
                              onClick={() => {
                                setDraft(draftFromRule(r));
                                setEditingId(r.id);
                              }}
                            >
                              Editar
                            </button>
                            <button type="button" className="btn-secondary btn-sm" onClick={() => void toggleRule(r)}>
                              {r.active ? "Desactivar" : "Activar"}
                            </button>
                            <button type="button" className="btn-secondary btn-sm" onClick={() => void deleteRule(r)}>
                              Borrar
                            </button>
                          </div>
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="panel stack">
          <h2>{editingId ? "Editar regla" : "Nueva regla"}</h2>
          {!isAdmin && (
            <AlertBanner>Solo un administrador puede crear o cambiar reglas. Puedes probar borradores.</AlertBanner>
          )}
          <form onSubmit={(e) => void saveRule(e)}>
            <label>
              Categoría (identificador)
              <input
                type="text"
                value={draft.category}
                maxLength={64}
                placeholder="orden_compra"
                onChange={(e) => setDraft({ ...draft, category: e.target.value })}
              />
            </label>
            <label>
              Nombre visible
              <input
                type="text"
                value={draft.label}
                maxLength={120}
                placeholder="Orden de compra"
                onChange={(e) => setDraft({ ...draft, label: e.target.value })}
              />
            </label>
            <label>
              Palabras clave (una por línea o separadas por coma; texto literal, sin expresiones regulares)
              <textarea
                rows={5}
                value={draft.keywordsText}
                onChange={(e) => setDraft({ ...draft, keywordsText: e.target.value })}
              />
            </label>
            <div className="grid-2">
              <label>
                Mínimo de aciertos
                <input
                  type="number"
                  min={1}
                  max={20}
                  value={draft.min_hits}
                  onChange={(e) => setDraft({ ...draft, min_hits: Number(e.target.value) })}
                />
              </label>
              <label>
                Prioridad (desempate)
                <input
                  type="number"
                  min={-100}
                  max={100}
                  value={draft.priority}
                  onChange={(e) => setDraft({ ...draft, priority: Number(e.target.value) })}
                />
              </label>
            </div>
            <label>
              <input
                type="checkbox"
                checked={draft.active}
                onChange={(e) => setDraft({ ...draft, active: e.target.checked })}
              />{" "}
              Activa
            </label>
            <div className="toolbar">
              {isAdmin && (
                <button type="submit" disabled={saving}>
                  {saving ? "Guardando..." : editingId ? "Guardar cambios" : "Crear regla"}
                </button>
              )}
              {editingId && (
                <button type="button" className="btn-secondary" onClick={resetDraft}>
                  Cancelar edición
                </button>
              )}
            </div>
          </form>
        </section>
      </div>

      <section className="panel stack">
        <h2>Probar contra un documento</h2>
        <p>Nada se guarda: muestra qué categoría saldría y qué palabras calzaron.</p>
        <div className="toolbar">
          <select aria-label="Documento a probar" value={testDoc} onChange={(e) => setTestDoc(e.target.value)}>
            <option value="">Elige un documento…</option>
            {docs.map((d) => (
              <option key={d.id} value={d.id}>
                {d.filename}
              </option>
            ))}
          </select>
          <button type="button" className="btn-secondary" disabled={testing} onClick={() => void runTest(false)}>
            Probar reglas actuales
          </button>
          <button type="button" disabled={testing} onClick={() => void runTest(true)}>
            Probar con el borrador
          </button>
        </div>
        {testResult && (
          <div className="stack">
            <p>
              <strong>{testResult.filename}</strong>: saldría{" "}
              <Badge tone={testResult.result.needs_review ? "warn" : "ok"}>
                {categoryName(testResult.result.category)}
              </Badge>{" "}
              ({sourceLabel(testResult.result.source)}). {reasonLabel(testResult.result.reason)}
            </p>
            <p>
              Hoy: {categoryName(testResult.current.category)} ({sourceLabel(testResult.current.source)}).
              {testResult.manual_kept && " Es una elección manual: el procesamiento no la cambiará."}
            </p>
            <p>
              Palabras que calzaron:{" "}
              {testResult.result.matched_keywords.length ? testResult.result.matched_keywords.join(", ") : "ninguna"}
              {" · "}páginas revisadas: {testResult.pages_looked_at}
            </p>
            {testResult.proposed_rule && (
              <p>
                Borrador «{testResult.proposed_rule.category}»: {testResult.proposed_rule.hits} acierto(s) de un
                mínimo de {testResult.proposed_rule.min_hits}
                {testResult.proposed_rule.matched_keywords.length
                  ? ` (${testResult.proposed_rule.matched_keywords.join(", ")})`
                  : ""}
                . {testResult.proposed_rule.wins ? "Ganaría." : "No ganaría."}
              </p>
            )}
            {testResult.result.candidates.length > 1 && (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Regla candidata</th>
                      <th>Aciertos</th>
                      <th>Prioridad</th>
                      <th>Palabras</th>
                    </tr>
                  </thead>
                  <tbody>
                    {testResult.result.candidates.map((c) => (
                      <tr key={c.category}>
                        <td>{c.label || c.category}</td>
                        <td className="tabular">{c.hits}</td>
                        <td className="tabular">{c.priority}</td>
                        <td>{c.matched_keywords.join(", ")}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </section>

      {isAdmin && (
        <section className="panel stack">
          <h2>Reclasificar documentos</h2>
          <p>
            Vuelve a aplicar las reglas actuales a los documentos procesados (hasta 2.000 por vez). Nunca cambia
            las categorías elegidas a mano.
          </p>
          <label>
            <input type="checkbox" checked={includeUnknown} onChange={(e) => setIncludeUnknown(e.target.checked)} />{" "}
            Incluir documentos clasificados antes de esta función (su origen es desconocido y pudo ser manual)
          </label>
          <div className="toolbar">
            <button type="button" disabled={reclassifying} onClick={() => void reclassify(0)}>
              {reclassifying ? "Reclasificando..." : "Reclasificar"}
            </button>
            {reclassResult?.has_more && reclassResult.next_offset !== null && (
              <button
                type="button"
                className="btn-secondary"
                disabled={reclassifying}
                onClick={() => void reclassify(reclassResult.next_offset ?? 0)}
              >
                Continuar con los siguientes
              </button>
            )}
          </div>
          {reclassResult && (
            <AlertBanner tone="ok">
              Revisados {formatNumberCL(reclassResult.processed)}, cambiaron {formatNumberCL(reclassResult.changed)},
              a revisión {formatNumberCL(reclassResult.needs_review)}, sin procesar{" "}
              {formatNumberCL(reclassResult.skipped_unprocessed)}, de origen desconocido sin tocar{" "}
              {formatNumberCL(reclassResult.skipped_unknown_source)}, en un flujo de aprobación sin tocar{" "}
              {formatNumberCL(reclassResult.skipped_approval_flow)}.
              {reclassResult.has_more ? " Quedan más documentos." : ""}
            </AlertBanner>
          )}
        </section>
      )}

      <section className="panel stack">
        <div className="section-head">
          <h2>Pendientes de revisión</h2>
          <Badge tone={(review?.total ?? 0) > 0 ? "warn" : "ok"}>
            {formatNumberCL(review?.total ?? 0)} pendiente(s)
          </Badge>
        </div>
        {!review || review.items.length === 0 ? (
          <EmptyState
            title="Bandeja al día"
            description="No hay documentos con clasificación dudosa en tus proyectos."
          />
        ) : (
          <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Documento</th>
                    <th>Categoría propuesta</th>
                    <th>Subido</th>
                    <th>Decisión</th>
                  </tr>
                </thead>
                <tbody>
                  {review.items.map((item) => {
                    const chosen = choices[item.document_id] ?? item.category ?? "";
                    return (
                      <tr key={item.document_id}>
                        <td>
                          <Link href={`/documents/${item.document_id}`} style={{ color: "var(--accent)" }}>
                            {item.filename}
                          </Link>
                        </td>
                        <td>
                          {categoryName(item.category)}
                          <div style={{ fontSize: 12, color: "var(--muted)" }}>{sourceLabel(item.category_source)}</div>
                        </td>
                        <td>{formatDateTimeCL(item.created_at)}</td>
                        <td>
                          <div className="toolbar">
                            <select
                              aria-label={`Categoría para ${item.filename}`}
                              value={chosen}
                              onChange={(e) => setChoices({ ...choices, [item.document_id]: e.target.value })}
                            >
                              {!categoryOptions.includes(chosen) && chosen && <option value={chosen}>{chosen}</option>}
                              {categoryOptions.map((c) => (
                                <option key={c} value={c}>
                                  {categoryName(c)}
                                </option>
                              ))}
                            </select>
                            <button
                              type="button"
                              className="btn-sm"
                              disabled={!chosen || resolving === item.document_id}
                              onClick={() => void resolve(item.document_id, chosen)}
                            >
                              {chosen === item.category ? "Confirmar" : "Cambiar"}
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <div className="toolbar">
              <button
                type="button"
                className="btn-secondary btn-sm"
                disabled={reviewOffset === 0}
                onClick={() => void loadReview(Math.max(0, reviewOffset - REVIEW_PAGE))}
              >
                Anteriores
              </button>
              <button
                type="button"
                className="btn-secondary btn-sm"
                disabled={review.next_offset === null}
                onClick={() => void loadReview(review.next_offset ?? 0)}
              >
                Siguientes
              </button>
            </div>
          </>
        )}
      </section>
    </AppShell>
  );
}

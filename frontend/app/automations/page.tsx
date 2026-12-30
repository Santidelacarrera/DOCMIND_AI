"use client";

import Link from "next/link";
import { FormEvent, ReactNode, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import {
  ACTION_LABELS,
  ACTION_TYPES,
  type ActionRow,
  type ActionType,
  type AutomationEvent,
  type AutomationRule,
  CONDITION_LABELS,
  type ConditionRow,
  type ConditionType,
  type DryRun,
  DATE_OP_LABELS,
  EVENT_LABELS,
  EVENT_PHRASES,
  EVENTS,
  OP_LABELS,
  type RulesResponse,
  type RunsPage,
  STATUS_LABELS,
  apiErrorMessage,
  buildRule,
  conditionTypesFor,
  describeRunDetail,
  emptyAction,
  emptyCondition,
  reasonText,
  ruleSentence,
  runsPath,
} from "../../lib/automations";
import { count, fieldLabel } from "../../lib/fieldLabels";
import { formatDateTimeCL, translateCategory } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import "./automations.css";

type Project = { id: string; name: string };
type DocumentRow = { id: string; filename: string };
type Workflow = { id: string; name: string };
type Hook = { id: string; url: string; active: boolean };

const PAGE = 20;

// The kinds DocuMind recognises by itself (app/classification.py); an organization's own go by their code.
const KNOWN_TYPES = ["invoice", "contract", "receipt", "policy", "financial_report", "spreadsheet", "presentation", "technical", "general"];
const TYPE_OPTIONS = KNOWN_TYPES.map((value) => ({ value, label: translateCategory(value) }));

// Common data, with the internal name beside it: a rule compares by that name, exactly.
const FIELD_KINDS: Record<string, ConditionRow["valueKind"]> = {
  monto_total: "number",
  monto_neto: "number",
  iva: "number",
  folio: "text",
  rut_emisor: "text",
  rut_receptor: "text",
  fecha_emision: "date",
  fecha_vencimiento: "date",
};
const FIELD_OPTIONS = Object.keys(FIELD_KINDS).map((value) => ({ value, label: `${fieldLabel(value)} (${value})` }));

/** A list of the usual answers that also lets you write another one. */
function PickOrType({
  label,
  value,
  onChange,
  options,
  other,
  placeholder,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: Array<{ value: string; label: string }>;
  other: string;
  placeholder: string;
}) {
  const [typing, setTyping] = useState(false);
  const writing = typing || (value !== "" && !options.some((o) => o.value === value));
  return (
    <>
      <select
        aria-label={label}
        value={writing ? "*" : value}
        onChange={(e) => {
          setTyping(e.target.value === "*");
          onChange(e.target.value === "*" ? "" : e.target.value);
        }}
      >
        <option value="">Elige</option>
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
        <option value="*">{other}</option>
      </select>
      {writing && (
        <input
          type="text"
          aria-label={`${label}, escrito`}
          value={value}
          maxLength={64}
          spellCheck={false}
          placeholder={placeholder}
          onChange={(e) => onChange(e.target.value)}
        />
      )}
    </>
  );
}

/** One line of the sentence a rule is written in: a linking word and what goes after it. */
function Line({ word, children }: { word: string; children: ReactNode }) {
  return (
    <div className="automations-line">
      <span className="automations-word">{word}</span>
      <div className="automations-parts">{children}</div>
    </div>
  );
}

async function errorText(res: Response, fallback: string): Promise<string> {
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  return apiErrorMessage(body.detail, fallback);
}

export default function AutomationsPage() {
  const { orgs, orgId, role, ready, authenticated, selectOrg } = useWorkspace();
  const isAdmin = role === "OWNER" || role === "ADMIN";
  const [userEmail, setUserEmail] = useState("");
  const [rules, setRules] = useState<AutomationRule[]>([]);
  const [limits, setLimits] = useState<RulesResponse["limits"] | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [hooks, setHooks] = useState<Hook[]>([]);
  const [runs, setRuns] = useState<RunsPage | null>(null);
  const [runFilter, setRunFilter] = useState({ ruleId: "", status: "" });
  const [offset, setOffset] = useState(0);
  const [name, setName] = useState("");
  const [event, setEvent] = useState<AutomationEvent>("document.processed");
  const [projectId, setProjectId] = useState("");
  const [conditions, setConditions] = useState<ConditionRow[]>([]);
  const [actions, setActions] = useState<ActionRow[]>([emptyAction()]);
  const [testDocument, setTestDocument] = useState("");
  const [testOutcome, setTestOutcome] = useState("");
  const [dryRun, setDryRun] = useState<{ ruleId: string; result: DryRun } | null>(null);
  const [loaded, setLoaded] = useState(false);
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

  const loadRules = useCallback(async () => {
    if (!orgId) return;
    const [rRes, pRes, dRes] = await Promise.all([
      api(`/api/v1/automations/rules?organization_id=${orgId}`),
      api(`/api/v1/projects?organization_id=${orgId}`),
      api(`/api/v1/documents?organization_id=${orgId}`),
    ]);
    setLoaded(true);
    if (rRes.ok) {
      const body = (await rRes.json()) as RulesResponse;
      setRules(body.items);
      setLimits(body.limits);
    } else setError(await errorText(rRes, "No se pudieron cargar las reglas."));
    if (pRes.ok) setProjects((await pRes.json()) as Project[]);
    if (dRes.ok) setDocuments(((await dRes.json()) as DocumentRow[]).slice(0, 200));
  }, [orgId]);

  const loadTargets = useCallback(async () => {
    if (!orgId || !isAdmin) return;
    const [wRes, hRes] = await Promise.all([
      api(`/api/v1/approvals/workflows?organization_id=${orgId}`),
      api(`/api/v1/webhooks?organization_id=${orgId}`),
    ]);
    if (wRes.ok) setWorkflows((await wRes.json()) as Workflow[]);
    if (hRes.ok) setHooks((await hRes.json()) as Hook[]);
  }, [orgId, isAdmin]);

  const loadRuns = useCallback(async () => {
    if (!orgId) return;
    const res = await api(runsPath(orgId, { ...runFilter, limit: PAGE, offset }));
    if (!res.ok) {
      setError(await errorText(res, "No se pudo cargar lo que han hecho las reglas."));
      return;
    }
    setRuns((await res.json()) as RunsPage);
  }, [orgId, runFilter, offset]);

  useEffect(() => {
    void Promise.resolve().then(loadRules);
  }, [loadRules]);
  useEffect(() => {
    void Promise.resolve().then(loadTargets);
  }, [loadTargets]);
  useEffect(() => {
    void Promise.resolve().then(loadRuns);
  }, [loadRuns]);

  const projectName = (id: string) => projects.find((p) => p.id === id)?.name ?? "";
  const names = {
    project: projectName,
    workflow: (id: string) => workflows.find((w) => w.id === id)?.name ?? "",
    webhook: (id: string) => hooks.find((h) => h.id === id)?.url ?? "",
  };

  function updateCondition(index: number, patch: Partial<ConditionRow>) {
    setConditions((prev) => prev.map((row, i) => (i === index ? { ...row, ...patch } : row)));
  }

  function updateAction(index: number, patch: Partial<ActionRow>) {
    setActions((prev) => prev.map((row, i) => (i === index ? { ...row, ...patch } : row)));
  }

  function changeEvent(value: AutomationEvent) {
    setEvent(value);
    if (value !== "approval.completed") setConditions((prev) => prev.filter((c) => c.type !== "approval_outcome"));
  }

  function pickField(index: number, field: string) {
    const kind = FIELD_KINDS[field];
    updateCondition(index, kind ? { field, valueKind: kind, value: "", op: "eq" } : { field });
  }

  async function createRule(e: FormEvent) {
    e.preventDefault();
    if (!orgId) return;
    setError(null);
    setNotice(null);
    const built = buildRule(event, conditions, actions);
    if ("error" in built) {
      setError(built.error);
      return;
    }
    const res = await api(`/api/v1/automations/rules?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({
        name: name.trim() || EVENT_LABELS[event],
        event,
        conditions: built.conditions,
        actions: built.actions,
        project_id: projectId || null,
      }),
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo crear la regla."));
      return;
    }
    setNotice("Regla creada. Empieza a correr con lo que pase desde ahora.");
    setName("");
    setConditions([]);
    setActions([emptyAction()]);
    await loadRules();
  }

  async function toggleRule(rule: AutomationRule) {
    if (!orgId) return;
    setError(null);
    const res = await api(`/api/v1/automations/rules/${rule.id}?organization_id=${orgId}`, {
      method: "PATCH",
      body: JSON.stringify({ active: !rule.active }),
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo cambiar la regla."));
      return;
    }
    await loadRules();
  }

  async function deleteRule(rule: AutomationRule) {
    if (!orgId) return;
    if (!window.confirm(`¿Eliminar la regla «${rule.name}»? También se borra la lista de lo que hizo.`)) return;
    setError(null);
    const res = await api(`/api/v1/automations/rules/${rule.id}?organization_id=${orgId}`, { method: "DELETE" });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo eliminar la regla."));
      return;
    }
    setNotice("Regla eliminada.");
    setOffset(0);
    await Promise.all([loadRules(), loadRuns()]);
  }

  async function testRule(rule: AutomationRule) {
    if (!orgId || !testDocument) {
      setError("Elige un documento para probar la regla.");
      return;
    }
    setError(null);
    const res = await api(`/api/v1/automations/rules/${rule.id}/test?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({ document_id: testDocument, approval_outcome: testOutcome || null }),
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo probar la regla."));
      return;
    }
    setDryRun({ ruleId: rule.id, result: (await res.json()) as DryRun });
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

  const activeCount = rules.filter((r) => r.active).length;
  const draft = buildRule(event, conditions, actions);

  function dryRunText(result: DryRun): string {
    if (!result.in_scope) return "Ese documento está en un proyecto donde esta regla no corre.";
    if (result.would_run) return "Con ese documento la regla se aplicaría. Fue solo una prueba: no se cambió nada.";
    const reasons = result.conditions.filter((c) => !c.matched).map((c) => reasonText(c.reason));
    return `Con ese documento la regla no se aplicaría: ${reasons.join("; ")}.`;
  }

  return (
    <AppShell current="automations" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        title="Reglas"
        description="Lo que DocuMind hace solo cuando pasa algo con un documento. Lo que diga un documento nunca decide qué se hace: eso se escribe aquí."
      />

      <div className="automations-messages">
        {error && (
          <AlertBanner tone="danger" role="alert">
            {error}
          </AlertBanner>
        )}
        {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}
      </div>

      <div className="stack">
        <section className="stack" aria-labelledby="rules-title">
          <div className="section-head">
            <h2 id="rules-title">
              {!loaded
                ? "Buscando las reglas"
                : rules.length === 0
                  ? "Todavía no hay reglas"
                  : count(activeCount, "regla corriendo", "reglas corriendo")}
            </h2>
            {rules.length > 0 && (
              <span className="quiet">Pueden correr hasta {limits?.active_rules ?? 20} a la vez</span>
            )}
          </div>
          {loaded && rules.length === 0 && (
            <p>
              {isAdmin
                ? "Escribe la primera aquí abajo. Sirve para lo que haces igual todas las semanas, como pedir aprobación para las facturas grandes."
                : "Un administrador puede escribirlas. Cuando haya una, aquí vas a ver qué hace."}
            </p>
          )}
          {rules.length > 0 && (
            <ul className="clean-list automations-rules">
              {rules.map((r) => (
                <li key={r.id} className={r.active ? undefined : "off"}>
                  <div className="automations-rule">
                    <p className="automations-sentence">{ruleSentence(r, names)}</p>
                    <span className="quiet">
                      {r.name}
                      {!r.active && " (en pausa)"}
                    </span>
                  </div>
                  {isAdmin && (
                    <div className="toolbar">
                      <button
                        type="button"
                        className="btn-ghost btn-sm"
                        aria-label={`${r.active ? "Pausar" : "Activar"} la regla ${r.name}`}
                        onClick={() => void toggleRule(r)}
                      >
                        {r.active ? "Pausar" : "Activar"}
                      </button>
                      <button
                        type="button"
                        className="btn-ghost btn-sm danger"
                        aria-label={`Eliminar la regla ${r.name}`}
                        onClick={() => void deleteRule(r)}
                      >
                        Eliminar
                      </button>
                    </div>
                  )}
                  {isAdmin && (
                    <details className="automations-try">
                      <summary>Probarla con un documento</summary>
                      <div className="toolbar">
                        <select
                          aria-label={`Documento para probar la regla ${r.name}`}
                          value={testDocument}
                          onChange={(e) => setTestDocument(e.target.value)}
                        >
                          <option value="">Elige un documento</option>
                          {documents.map((d) => (
                            <option key={d.id} value={d.id}>
                              {d.filename}
                            </option>
                          ))}
                        </select>
                        {r.event === "approval.completed" && (
                          <select
                            aria-label="Cómo terminó la aprobación, para la prueba"
                            value={testOutcome}
                            onChange={(e) => setTestOutcome(e.target.value)}
                          >
                            <option value="">Sin decir cómo terminó</option>
                            <option value="approved">Como si se aprobara</option>
                            <option value="rejected">Como si se rechazara</option>
                          </select>
                        )}
                        <button
                          type="button"
                          className="btn-secondary"
                          disabled={!testDocument}
                          onClick={() => void testRule(r)}
                        >
                          Probar
                        </button>
                      </div>
                      {dryRun && dryRun.ruleId === r.id && <p role="status">{dryRunText(dryRun.result)}</p>}
                    </details>
                  )}
                </li>
              ))}
            </ul>
          )}

          {isAdmin && (
            <details
              className="automations-new"
              key={loaded && rules.length === 0 ? "first" : "more"}
              open={loaded && rules.length === 0}
            >
              <summary>Escribir una regla</summary>
              <form onSubmit={createRule} className="card automations-form">
                <Line word="Cuando">
                  <select
                    aria-label="Cuando"
                    className="wide"
                    value={event}
                    onChange={(e) => changeEvent(e.target.value as AutomationEvent)}
                  >
                    {EVENTS.map((ev) => (
                      <option key={ev} value={ev}>
                        {EVENT_PHRASES[ev]}
                      </option>
                    ))}
                  </select>
                  <select aria-label="En qué proyecto" value={projectId} onChange={(e) => setProjectId(e.target.value)}>
                    <option value="">en cualquier proyecto</option>
                    {projects.map((p) => (
                      <option key={p.id} value={p.id}>
                        en {p.name}
                      </option>
                    ))}
                  </select>
                </Line>

                {conditions.map((row, i) => (
                  <Line key={i} word={i === 0 ? "si" : "y"}>
                    <select
                      aria-label={`Condición ${i + 1}`}
                      value={row.type}
                      onChange={(e) => updateCondition(i, emptyCondition(e.target.value as ConditionType))}
                    >
                      {conditionTypesFor(event).map((t) => (
                        <option key={t} value={t}>
                          {CONDITION_LABELS[t]}
                        </option>
                      ))}
                    </select>
                    {row.type === "category" && (
                      <PickOrType
                        label="Tipo de documento"
                        value={row.equals}
                        onChange={(equals) => updateCondition(i, { equals })}
                        options={TYPE_OPTIONS}
                        other="Otro, por su código"
                        placeholder="orden_compra"
                      />
                    )}
                    {row.type === "project" && (
                      <select
                        aria-label="Proyecto"
                        value={row.projectId}
                        onChange={(e) => updateCondition(i, { projectId: e.target.value })}
                      >
                        <option value="">Elige un proyecto</option>
                        {projects.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.name}
                          </option>
                        ))}
                      </select>
                    )}
                    {row.type === "approval_outcome" && (
                      <select
                        aria-label="Cómo terminó la aprobación"
                        value={row.equals}
                        onChange={(e) => updateCondition(i, { equals: e.target.value })}
                      >
                        <option value="approved">aprobada</option>
                        <option value="rejected">rechazada</option>
                      </select>
                    )}
                    {row.type === "low_confidence" && (
                      <>
                        <label className="short">
                          Datos dudosos, al menos
                          <input
                            type="number"
                            min={1}
                            max={50}
                            value={row.minFields}
                            onChange={(e) => updateCondition(i, { minFields: e.target.value })}
                          />
                        </label>
                        <label className="short">
                          Dudoso si baja de
                          <input
                            type="text"
                            inputMode="decimal"
                            value={row.threshold}
                            onChange={(e) => updateCondition(i, { threshold: e.target.value })}
                            placeholder="0,7"
                          />
                        </label>
                        <span className="quiet note">La confianza va de 0 a 1. Si lo dejas vacío, se usa la de siempre.</span>
                      </>
                    )}
                    {row.type === "field" && (
                      <>
                        <PickOrType
                          label="Qué dato"
                          value={row.field}
                          onChange={(field) => pickField(i, field)}
                          options={FIELD_OPTIONS}
                          other="Otro, por su nombre interno"
                          placeholder="centro_costo"
                        />
                        <select
                          aria-label="Qué clase de dato es"
                          className="narrow"
                          value={row.valueKind}
                          onChange={(e) =>
                            updateCondition(i, {
                              valueKind: e.target.value as ConditionRow["valueKind"],
                              value: "",
                              op: "eq",
                            })
                          }
                        >
                          <option value="number">un número que</option>
                          <option value="date">una fecha que</option>
                          <option value="text">un texto que</option>
                        </select>
                        <select
                          aria-label="Comparación"
                          className="compare"
                          value={row.op}
                          onChange={(e) => updateCondition(i, { op: e.target.value })}
                        >
                          {Object.entries(row.valueKind === "date" ? DATE_OP_LABELS : OP_LABELS)
                            .filter(([op]) => row.valueKind !== "text" || op === "eq" || op === "ne")
                            .map(([op, label]) => (
                              <option key={op} value={op}>
                                {label}
                              </option>
                            ))}
                        </select>
                        <input
                          aria-label="Valor"
                          className="narrow"
                          type={row.valueKind === "date" ? "date" : "text"}
                          inputMode={row.valueKind === "number" ? "decimal" : undefined}
                          value={row.value}
                          maxLength={256}
                          onChange={(e) => updateCondition(i, { value: e.target.value })}
                          placeholder={row.valueKind === "number" ? "500.000" : row.valueKind === "text" ? "tal como aparece" : ""}
                        />
                      </>
                    )}
                    <button
                      type="button"
                      className="btn-ghost btn-sm danger"
                      aria-label={`Quitar la condición ${i + 1}`}
                      onClick={() => setConditions((prev) => prev.filter((_, j) => j !== i))}
                    >
                      Quitar
                    </button>
                  </Line>
                ))}
                <Line word="">
                  <button
                    type="button"
                    className="btn-ghost btn-sm"
                    disabled={conditions.length >= (limits?.conditions_per_rule ?? 10)}
                    onClick={() => setConditions((prev) => [...prev, emptyCondition()])}
                  >
                    {conditions.length === 0 ? "Agregar una condición" : "Agregar otra condición"}
                  </button>
                  {conditions.length === 0 && <span className="quiet">Sin condiciones, corre siempre.</span>}
                </Line>

                {actions.map((row, i) => (
                  <Line key={i} word={i === 0 ? "entonces" : "y"}>
                    <select
                      aria-label={`Acción ${i + 1}`}
                      className="wide"
                      value={row.type}
                      onChange={(e) => updateAction(i, emptyAction(e.target.value as ActionType))}
                    >
                      {ACTION_TYPES.map((t) => (
                        <option key={t} value={t}>
                          {ACTION_LABELS[t]}
                        </option>
                      ))}
                    </select>
                    {row.type === "add_tag" && (
                      <input
                        type="text"
                        aria-label="Etiqueta"
                        value={row.tag}
                        maxLength={40}
                        onChange={(e) => updateAction(i, { tag: e.target.value })}
                        placeholder="revisar"
                      />
                    )}
                    {row.type === "set_category" && (
                      <>
                        <PickOrType
                          label="Tipo que le pone"
                          value={row.category}
                          onChange={(category) => updateAction(i, { category })}
                          options={TYPE_OPTIONS}
                          other="Otro, por su código"
                          placeholder="orden_compra"
                        />
                        <span className="quiet note">Si una persona ya eligió el tipo, no se cambia.</span>
                      </>
                    )}
                    {row.type === "request_approval" && (
                      <select
                        aria-label="Flujo de aprobación"
                        value={row.workflowId}
                        onChange={(e) => updateAction(i, { workflowId: e.target.value })}
                      >
                        <option value="">con el flujo que corresponda</option>
                        {workflows.map((w) => (
                          <option key={w.id} value={w.id}>
                            con {w.name}
                          </option>
                        ))}
                      </select>
                    )}
                    {row.type === "send_webhook" && (
                      <>
                        <select
                          aria-label="Webhook registrado"
                          value={row.webhookId}
                          onChange={(e) => updateAction(i, { webhookId: e.target.value })}
                        >
                          <option value="">Elige un webhook</option>
                          {hooks.map((h) => (
                            <option key={h.id} value={h.id}>
                              {h.url}
                              {h.active ? "" : " (apagado)"}
                            </option>
                          ))}
                        </select>
                        {hooks.length === 0 && (
                          <p className="quiet">
                            Todavía no hay ninguno. Se registran en <Link href="/webhooks">Conexiones</Link>.
                          </p>
                        )}
                      </>
                    )}
                    {actions.length > 1 && (
                      <button
                        type="button"
                        className="btn-ghost btn-sm danger"
                        aria-label={`Quitar la acción ${i + 1}`}
                        onClick={() => setActions((prev) => prev.filter((_, j) => j !== i))}
                      >
                        Quitar
                      </button>
                    )}
                  </Line>
                ))}
                <Line word="">
                  <button
                    type="button"
                    className="btn-ghost btn-sm"
                    disabled={actions.length >= (limits?.actions_per_rule ?? 10)}
                    onClick={() => setActions((prev) => [...prev, emptyAction()])}
                  >
                    Agregar otra acción
                  </button>
                </Line>

                <div className="automations-save">
                  <p className="automations-sentence" aria-live="polite">
                    {"error" in draft
                      ? "Cuando esté completa, aquí vas a leer la regla entera."
                      : ruleSentence({ event, project_id: projectId || null, ...draft }, names)}
                  </p>
                  <label>
                    Nombre corto para reconocerla (opcional)
                    <input
                      type="text"
                      value={name}
                      maxLength={120}
                      onChange={(e) => setName(e.target.value)}
                      placeholder="Facturas grandes"
                    />
                  </label>
                  <button type="submit">Crear regla</button>
                </div>
              </form>
            </details>
          )}
        </section>

        <section className="panel stack" aria-labelledby="runs-title">
          <div className="section-head">
            <h2 id="runs-title">Lo que han hecho</h2>
            <div className="toolbar automations-filters">
              <select
                aria-label="Ver solo una regla"
                value={runFilter.ruleId}
                onChange={(e) => {
                  setOffset(0);
                  setRunFilter((prev) => ({ ...prev, ruleId: e.target.value }));
                }}
              >
                <option value="">Todas las reglas</option>
                {rules.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
              </select>
              <select
                aria-label="Ver solo un resultado"
                value={runFilter.status}
                onChange={(e) => {
                  setOffset(0);
                  setRunFilter((prev) => ({ ...prev, status: e.target.value }));
                }}
              >
                <option value="">Cualquier resultado</option>
                <option value="ok">{STATUS_LABELS.ok}</option>
                <option value="skipped">{STATUS_LABELS.skipped}</option>
                <option value="failed">{STATUS_LABELS.failed}</option>
              </select>
            </div>
          </div>
          {!runs && <p className="quiet">Buscando lo que han hecho las reglas</p>}
          {runs && runs.items.length === 0 && (
            <EmptyState
              title={runFilter.ruleId || runFilter.status ? "Nada con ese filtro" : "Ninguna regla ha corrido todavía"}
              description={
                runFilter.ruleId || runFilter.status
                  ? "Elige otra regla u otro resultado."
                  : "Cada vez que una regla mire un documento que puedes ver, aquí queda anotado qué hizo o por qué no se aplicó."
              }
            />
          )}
          {runs && runs.items.length > 0 && (
            <ul className="clean-list automations-runs">
              {runs.items.map((run) => (
                <li key={run.id}>
                  <div>
                    <strong>{run.rule_name}</strong>
                    {run.document_id && (
                      <>
                        {" "}
                        en <Link href={`/documents/${run.document_id}`}>{run.filename}</Link>
                      </>
                    )}
                    {run.detail && <div>{describeRunDetail(run.detail)}</div>}
                    <div className="quiet">
                      {EVENT_LABELS[run.event] ?? run.event}
                      {run.created_at && `, ${formatDateTimeCL(run.created_at)}`}
                    </div>
                  </div>
                  <span>
                    {run.status === "failed" ? (
                      <Badge tone="danger">{STATUS_LABELS.failed}</Badge>
                    ) : (
                      STATUS_LABELS[run.status]
                    )}
                  </span>
                </li>
              ))}
            </ul>
          )}
          {runs && runs.total > PAGE && (
            <div className="toolbar">
              <button
                type="button"
                className="btn-ghost btn-sm"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE))}
              >
                Anteriores
              </button>
              <span>
                {offset + 1} a {Math.min(offset + PAGE, runs.total)} de {runs.total}
              </span>
              <button
                type="button"
                className="btn-ghost btn-sm"
                disabled={runs.next_offset === null}
                onClick={() => setOffset(offset + PAGE)}
              >
                Siguientes
              </button>
            </div>
          )}
        </section>
      </div>
    </AppShell>
  );
}

"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import RowMenu from "../../components/RowMenu";
import { AlertBanner, EmptyState, PageHeader } from "../../components/ui";
import {
  ALERTS_CHANGED_EVENT,
  type AlertEvidence,
  type AlertKind,
  type AlertNotification,
  type AlertRule,
  EMPTY_FORM,
  KIND_LABELS,
  KINDS,
  type NotificationPage,
  type RuleForm,
  apiErrorMessage,
  buildParams,
  describeRule,
  noticeLine,
  notificationsPath,
  readableBody,
} from "../../lib/alerts";
import { api } from "../../lib/api";
import { count, fieldLabel, toShown } from "../../lib/fieldLabels";
import { formatDateCL, formatDateTimeCL, formatNumberCL, translateCategory } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import "./alerts.css";

type Project = { id: string; name: string };
type DocumentRow = { id: string; filename: string };
type TestResult = { would_fire: boolean; findings: { title: string; body: string }[] };

const PAGE = 20;

/** Kinds of document to pick by name; any other is typed as the organization wrote it. */
const CATEGORIES = [
  "invoice",
  "receipt",
  "contract",
  "policy",
  "financial_report",
  "spreadsheet",
  "presentation",
  "technical",
  "general",
];

const AMOUNT_FIELDS = ["monto_total", "monto_neto", "monto_iva", "monto_exento"];
const DATE_FIELDS = ["fecha_vencimiento", "fecha_emision"];

async function errorText(res: Response, fallback: string): Promise<string> {
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  return apiErrorMessage(body.detail, fallback);
}

/** Where the notice comes from: the words of the document and their page. */
function Evidence({ ev, item }: { ev: AlertEvidence; item: AlertNotification }) {
  const said = ev.snippet ? `«${ev.snippet}»` : ev.value ? toShown(ev.value) : "";
  // One passage speaks for itself; with several doubtful fields, each one needs its name.
  const alone = (item.payload.evidence ?? []).length === 1 && Boolean(ev.snippet);
  if (!said && !ev.page) return null;
  return (
    <p>
      {!alone && ev.field && `${fieldLabel(ev.field)}: `}
      {said && <span className="printed">{said}</span>}
      {ev.page && (
        <>
          {said && ", "}
          {item.document_id ? (
            <Link href={`/documents/${item.document_id}?page=${ev.page}`}>página {ev.page}</Link>
          ) : (
            `página ${ev.page}`
          )}
        </>
      )}
    </p>
  );
}

/** One line per notice: the document and what happened. The words behind it open under that line. */
function Notice({ n, onRead }: { n: AlertNotification; onRead: () => void }) {
  const line = noticeLine(n.body);
  const evidence = n.payload.evidence ?? [];
  const pages = [...new Set(evidence.map((ev) => ev.page).filter(Boolean))];
  const page = pages.length === 1 ? pages[0] : null;
  const name = line.filename ?? n.title;
  return (
    <li className={n.read_at ? undefined : "alerts-unread"}>
      <div>
        <h3>
          {!n.read_at && <span className="sr-only">Sin leer: </span>}
          {n.document_id ? (
            <Link href={`/documents/${n.document_id}${page ? `?page=${page}` : ""}`}>{name}</Link>
          ) : (
            name
          )}
          {page && <span className="quiet">página {page}</span>}
        </h3>
        <details>
          <summary>{line.text}</summary>
          {evidence.slice(0, 3).map((ev, i) => (
            <Evidence key={i} ev={ev} item={n} />
          ))}
          {line.more && <p>{line.more}</p>}
          <p>Regla «{n.payload.rule_name ?? n.title}»</p>
        </details>
      </div>
      {n.created_at && (
        <time className="quiet" dateTime={n.created_at} title={formatDateTimeCL(n.created_at)}>
          {formatDateCL(n.created_at)}
        </time>
      )}
      {!n.read_at && (
        <RowMenu label={`Opciones de ${name}`}>
          <button type="button" className="btn-ghost btn-sm" aria-label={`Marcar como leído: ${n.title}`} onClick={onRead}>
            Marcar como leído
          </button>
        </RowMenu>
      )}
    </li>
  );
}

function announce() {
  window.dispatchEvent(new Event(ALERTS_CHANGED_EVENT));
}

export default function AlertsPage() {
  const { orgs, orgId, role, ready, authenticated, selectOrg } = useWorkspace();
  const isAdmin = role === "OWNER" || role === "ADMIN";
  const [userEmail, setUserEmail] = useState("");
  const [rules, setRules] = useState<AlertRule[]>([]);
  const [rulesLoaded, setRulesLoaded] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [inbox, setInbox] = useState<NotificationPage | null>(null);
  const [onlyUnread, setOnlyUnread] = useState(true);
  const [offset, setOffset] = useState(0);
  const [name, setName] = useState("");
  const [kind, setKind] = useState<AlertKind>("field_threshold");
  const [projectId, setProjectId] = useState("");
  const [form, setForm] = useState<RuleForm>(EMPTY_FORM);
  const [otherCategory, setOtherCategory] = useState(false);
  const [testing, setTesting] = useState("");
  const [testDocument, setTestDocument] = useState("");
  const [testResult, setTestResult] = useState<{ ruleId: string; result: TestResult } | null>(null);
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
      api(`/api/v1/alerts/rules?organization_id=${orgId}`),
      api(`/api/v1/projects?organization_id=${orgId}`),
      api(`/api/v1/documents?organization_id=${orgId}`),
    ]);
    if (rRes.ok) {
      setRules((await rRes.json()) as AlertRule[]);
      setRulesLoaded(true);
    } else setError(await errorText(rRes, "No se pudieron cargar las reglas. Prueba de nuevo en un momento."));
    if (pRes.ok) setProjects((await pRes.json()) as Project[]);
    if (dRes.ok) setDocuments(((await dRes.json()) as DocumentRow[]).slice(0, 200));
  }, [orgId]);

  const loadInbox = useCallback(async () => {
    if (!orgId) return;
    const res = await api(notificationsPath(orgId, { unread: onlyUnread, limit: PAGE, offset }));
    if (!res.ok) {
      setError(await errorText(res, "No se pudieron cargar las alertas. Prueba de nuevo en un momento."));
      return;
    }
    setInbox((await res.json()) as NotificationPage);
  }, [orgId, onlyUnread, offset]);

  useEffect(() => {
    void Promise.resolve().then(loadRules);
  }, [loadRules]);

  useEffect(() => {
    void Promise.resolve().then(loadInbox);
  }, [loadInbox]);

  function setField(key: keyof RuleForm, value: string) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  async function createRule(e: FormEvent) {
    e.preventDefault();
    if (!orgId) return;
    setError(null);
    setNotice(null);
    const built = buildParams(kind, form);
    if ("error" in built) {
      setError(built.error);
      return;
    }
    const res = await api(`/api/v1/alerts/rules?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({
        name: name.trim() || KIND_LABELS[kind],
        kind,
        params: built.params,
        project_id: projectId || null,
      }),
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo crear la regla."));
      return;
    }
    setNotice("Regla creada, para los documentos que se lean desde ahora.");
    setName("");
    setForm(EMPTY_FORM);
    setOtherCategory(false);
    await loadRules();
  }

  async function toggleRule(rule: AlertRule) {
    if (!orgId) return;
    setError(null);
    const res = await api(`/api/v1/alerts/rules/${rule.id}?organization_id=${orgId}`, {
      method: "PATCH",
      body: JSON.stringify({ active: !rule.active }),
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo actualizar la regla."));
      return;
    }
    await loadRules();
  }

  async function deleteRule(rule: AlertRule) {
    if (!orgId) return;
    if (!window.confirm(`¿Eliminar la regla «${rule.name}» y los avisos que dejó?`)) return;
    setError(null);
    const res = await api(`/api/v1/alerts/rules/${rule.id}?organization_id=${orgId}`, { method: "DELETE" });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo eliminar la regla."));
      return;
    }
    setNotice("Regla eliminada.");
    await Promise.all([loadRules(), loadInbox()]);
    announce();
  }

  async function testRule(e: FormEvent, rule: AlertRule) {
    e.preventDefault();
    if (!orgId || !testDocument) {
      setError("Elige con qué documento probar la regla.");
      return;
    }
    setError(null);
    const res = await api(`/api/v1/alerts/rules/${rule.id}/test?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({ document_id: testDocument }),
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo probar la regla."));
      return;
    }
    setTestResult({ ruleId: rule.id, result: (await res.json()) as TestResult });
  }

  async function runDue() {
    if (!orgId) return;
    setError(null);
    const res = await api(`/api/v1/alerts/run-due?organization_id=${orgId}`, { method: "POST" });
    if (!res.ok) {
      setError(await errorText(res, "No se pudieron revisar los vencimientos."));
      return;
    }
    const body = (await res.json()) as { notifications: number };
    setNotice(
      body.notifications === 0
        ? "Vencimientos revisados: no hay avisos nuevos."
        : `Vencimientos revisados: ${count(body.notifications, "aviso nuevo", "avisos nuevos")}.`,
    );
    await loadInbox();
    announce();
  }

  async function markRead(item: AlertNotification) {
    if (!orgId) return;
    const res = await api(`/api/v1/alerts/notifications/${item.id}/read?organization_id=${orgId}`, {
      method: "POST",
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo marcar como leída."));
      return;
    }
    await loadInbox();
    announce();
  }

  async function markAll() {
    if (!orgId) return;
    const res = await api(`/api/v1/alerts/notifications/read-all?organization_id=${orgId}`, { method: "POST" });
    if (!res.ok) {
      setError(await errorText(res, "No se pudieron marcar las alertas."));
      return;
    }
    setOffset(0);
    await loadInbox();
    announce();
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

  const projectName = (id: string) => projects.find((p) => p.id === id)?.name ?? "un proyecto";

  const unread = inbox?.unread_count ?? 0;
  // With rules and nothing unread, «Estás al día» already says it all.
  const nothingYet =
    inbox !== null && rulesLoaded && inbox.items.length === 0 && (rules.length === 0 || !onlyUnread);

  return (
    <AppShell current="alerts" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        title="Alertas"
        actions={
          isAdmin ? (
            <button type="button" className="btn-secondary" onClick={() => void runDue()}>
              Revisar vencimientos
            </button>
          ) : undefined
        }
      />

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}
      {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}

      <div className="alerts-layout">
        <section className="stack" aria-labelledby="inbox-title">
          <div className="section-head">
            <h2 id="inbox-title">
              {!inbox ? (
                "Buscando tus avisos"
              ) : unread > 0 ? (
                <mark>{count(unread, "aviso sin leer", "avisos sin leer")}</mark>
              ) : nothingYet ? (
                "Avisos"
              ) : (
                "Estás al día"
              )}
            </h2>
            <div className="toolbar">
              <label className="inline-check">
                <input
                  type="checkbox"
                  checked={onlyUnread}
                  onChange={(e) => {
                    setOffset(0);
                    setOnlyUnread(e.target.checked);
                  }}
                />
                Solo sin leer
              </label>
              {unread > 0 && (
                <button type="button" className="btn-ghost btn-sm" onClick={() => void markAll()}>
                  Marcar todos como leídos
                </button>
              )}
            </div>
          </div>
          {nothingYet && (
            <EmptyState
              title="Todavía no hay avisos"
              description={
                rules.length > 0
                  ? "Llegan cuando un documento cumple una regla."
                  : isAdmin
                    ? "Crea una regla que diga de qué avisarte."
                    : "Un administrador tiene que crear las reglas."
              }
            />
          )}
          {inbox && inbox.items.length > 0 && (
            <ul className="alerts-list">
              {inbox.items.map((n) => (
                <Notice key={n.id} n={n} onRead={() => void markRead(n)} />
              ))}
            </ul>
          )}
          {inbox && inbox.total > PAGE && (
            <div className="toolbar">
              <button
                type="button"
                className="btn-ghost btn-sm"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE))}
              >
                Más nuevos
              </button>
              <span>
                {offset + 1} a {Math.min(offset + PAGE, inbox.total)} de {formatNumberCL(inbox.total)}
              </span>
              <button
                type="button"
                className="btn-ghost btn-sm"
                disabled={offset + PAGE >= inbox.total}
                onClick={() => setOffset(offset + PAGE)}
              >
                Más antiguos
              </button>
            </div>
          )}
        </section>

        <section className="stack alerts-rules" aria-labelledby="rules-title">
          <h2 id="rules-title">Reglas</h2>

          {rules.length > 0 && (
            <ul className="clean-list">
              {rules.map((r) => (
                <li key={r.id} className={r.active ? undefined : "alerts-paused"}>
                  <div>
                    <strong>
                      {r.name}
                      {!r.active && " (en pausa)"}
                    </strong>
                    <span className="quiet">
                      {describeRule(r, translateCategory)}
                      {r.project_id && `, en ${projectName(r.project_id)}`}
                    </span>
                  </div>
                  {isAdmin && (
                    <RowMenu label={`Opciones de ${r.name}`}>
                      <button
                        type="button"
                        className="btn-ghost btn-sm"
                        aria-label={`Probar ${r.name}`}
                        onClick={() => {
                          setTestResult(null);
                          setTesting(r.id);
                        }}
                      >
                        Probar
                      </button>
                      <button
                        type="button"
                        className="btn-ghost btn-sm"
                        aria-label={`${r.active ? "Pausar" : "Activar"} ${r.name}`}
                        onClick={() => void toggleRule(r)}
                      >
                        {r.active ? "Pausar" : "Activar"}
                      </button>
                      <button
                        type="button"
                        className="btn-ghost btn-sm danger"
                        aria-label={`Eliminar ${r.name}`}
                        onClick={() => void deleteRule(r)}
                      >
                        Eliminar
                      </button>
                    </RowMenu>
                  )}
                  {testing === r.id && (
                    <form className="alerts-test" onSubmit={(e) => void testRule(e, r)}>
                      <label>
                        Probar con (no manda avisos)
                        <select
                          autoFocus
                          value={testDocument}
                          onChange={(e) => {
                            setTestResult(null);
                            setTestDocument(e.target.value);
                          }}
                        >
                          <option value="">Elige un documento</option>
                          {documents.map((d) => (
                            <option key={d.id} value={d.id}>
                              {d.filename}
                            </option>
                          ))}
                        </select>
                      </label>
                      <div className="toolbar">
                        <button type="submit" className="btn-secondary btn-sm">
                          Probar
                        </button>
                        <button type="button" className="btn-ghost btn-sm" onClick={() => setTesting("")}>
                          Cerrar
                        </button>
                      </div>
                      {testResult?.ruleId === r.id && (
                        <p role="status">
                          {testResult.result.would_fire
                            ? `Avisaría. ${testResult.result.findings.map((f) => noticeLine(f.body).text).join(". ")}`
                            : "No avisaría."}
                        </p>
                      )}
                    </form>
                  )}
                </li>
              ))}
            </ul>
          )}
          {rulesLoaded && rules.length === 0 && !isAdmin && <p>Todavía no hay.</p>}

          {/* Open while there is no rule at all. */}
          {isAdmin && rulesLoaded && (
            <details key={rules.length === 0 ? "first" : "more"} open={rules.length === 0}>
              <summary>Crear una regla</summary>
              <form onSubmit={createRule}>
                <label>
                  Avisar cuando
                  <select value={kind} onChange={(e) => setKind(e.target.value as AlertKind)}>
                    {KINDS.map((k) => (
                      <option key={k} value={k}>
                        {KIND_LABELS[k]}
                      </option>
                    ))}
                  </select>
                </label>

                {kind === "field_threshold" && (
                  <div className="alerts-pair">
                    <label>
                      El monto es
                      <select value={form.op} onChange={(e) => setField("op", e.target.value)}>
                        <option value="gt">mayor que</option>
                        <option value="gte">mayor o igual a</option>
                        <option value="lt">menor que</option>
                        <option value="lte">menor o igual a</option>
                      </select>
                    </label>
                    <label>
                      Pesos
                      <input
                        type="text"
                        inputMode="numeric"
                        value={form.amount}
                        onChange={(e) => setField("amount", e.target.value)}
                        placeholder="5.000.000"
                        required
                      />
                    </label>
                  </div>
                )}
                {kind === "date_due" && (
                  <label>
                    Días de anticipación
                    <input
                      type="number"
                      min={0}
                      max={365}
                      value={form.days}
                      onChange={(e) => setField("days", e.target.value)}
                      required
                    />
                  </label>
                )}
                {(kind === "field_threshold" || kind === "date_due") && (
                  <label>
                    {kind === "field_threshold" ? "Qué monto" : "Qué fecha"}
                    <input
                      type="text"
                      value={form.field}
                      maxLength={64}
                      list="alerts-fields"
                      onChange={(e) => setField("field", e.target.value)}
                      placeholder={kind === "field_threshold" ? "Cualquiera" : "Cualquier vencimiento"}
                    />
                    <datalist id="alerts-fields">
                      {(kind === "field_threshold" ? AMOUNT_FIELDS : DATE_FIELDS).map((f) => (
                        <option key={f} value={f}>
                          {fieldLabel(f)}
                        </option>
                      ))}
                    </datalist>
                  </label>
                )}
                {kind === "low_confidence" && (
                  <>
                    <label>
                      Datos con dudas, como mínimo
                      <input
                        type="number"
                        min={1}
                        max={50}
                        value={form.minFields}
                        onChange={(e) => setField("minFields", e.target.value)}
                      />
                    </label>
                    <label>
                      Seguridad de lectura mínima, de 0 a 1
                      <input
                        type="text"
                        inputMode="decimal"
                        value={form.threshold}
                        onChange={(e) => setField("threshold", e.target.value)}
                        placeholder="La misma de Por revisar"
                      />
                    </label>
                  </>
                )}
                {kind === "new_document_category" && (
                  <>
                    <label>
                      Tipo de documento
                      <select
                        value={otherCategory ? "other" : form.category}
                        required
                        onChange={(e) => {
                          const other = e.target.value === "other";
                          setOtherCategory(other);
                          setField("category", other ? "" : e.target.value);
                        }}
                      >
                        <option value="">Elige uno</option>
                        {CATEGORIES.map((c) => (
                          <option key={c} value={c}>
                            {translateCategory(c)}
                          </option>
                        ))}
                        <option value="other">Otro de tu organización</option>
                      </select>
                    </label>
                    {otherCategory && (
                      <label>
                        Nombre del tipo, como está en Clasificación
                        <input
                          type="text"
                          value={form.category}
                          maxLength={64}
                          onChange={(e) => setField("category", e.target.value)}
                          required
                        />
                      </label>
                    )}
                  </>
                )}

                <label>
                  En qué proyecto
                  <select value={projectId} onChange={(e) => setProjectId(e.target.value)}>
                    <option value="">Todos los proyectos</option>
                    {projects.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Nombre (opcional)
                  <input
                    type="text"
                    value={name}
                    maxLength={120}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="Facturas sobre $5.000.000"
                  />
                </label>
                <button type="submit" disabled={rules.length >= 50}>
                  Crear regla
                </button>
                {rules.length >= 50 && <p>Ya hay 50 reglas, el máximo. Elimina una.</p>}
              </form>
            </details>
          )}
        </section>
      </div>
    </AppShell>
  );
}

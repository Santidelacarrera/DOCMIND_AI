"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { monthRange, monthTitle, shiftMonth, type YearMonth } from "../../lib/calendar";
import { count, toShown } from "../../lib/fieldLabels";
import { formatCLP, formatDateCL } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import "./tax.css";

type Project = { id: string; name: string };

type Evidence = {
  role: string;
  label: string;
  field: string;
  value: unknown;
  page: number | null;
  snippet: string | null;
};

type FindingDocument = {
  document_id: string;
  filename: string;
  project_id: string;
  evidence: Evidence[];
};

type Finding = {
  type: string;
  severity: "alta" | "media" | "baja";
  message: string;
  documents: FindingDocument[];
};

type NotEvaluable = { document_id: string; filename: string; check: string; reason: string };

type ReviewResult = {
  documents_reviewed: number;
  truncated: boolean;
  summary: { findings: number; not_evaluable: number; by_type: Record<string, number> };
  findings: Finding[];
  not_evaluable: NotEvaluable[];
};

type Supplier = {
  emisor_rut: string;
  razon_social: string | null;
  documents: number;
  credit_notes: number;
  neto: number;
  iva: number;
  exento: number;
  total: number;
  missing: Record<string, number>;
  /** Documentos en otra moneda: no suman a los montos en pesos; totales por moneda, sin convertir. */
  documents_foreign_currency?: number;
  foreign_currency?: Record<string, { documents: number; total: number }>;
  date_from: string | null;
  date_to: string | null;
};

type SuppliersResult = {
  documents_reviewed: number;
  truncated: boolean;
  suppliers: Supplier[];
  documents_without_valid_issuer_rut: number;
  documents_foreign_currency?: number;
};

/** Qué entra al libro de compras: con RUT propio guardado, solo lo recibido por ese RUT. */
type PurchaseBookScope = {
  truncated: boolean;
  own_rut_configured: boolean;
  own_rut: string | null;
  documents_reviewed: number;
  documents_included: number;
  excluded: {
    receptor_mismatch: number;
    receptor_missing: number;
    receptor_invalid: number;
    purchase_invoice_not_own?: number;
  };
};

type Tab = "findings" | "suppliers" | "export";

const FINDING_LABELS: Record<string, string> = {
  folio_repetido: "Folio repetido",
  iva_descuadre: "El IVA no cuadra",
  iva_en_exento: "Exento con IVA",
  total_descuadre: "El total no cuadra",
  rut_invalido: "RUT no válido",
};

const CHECK_LABELS: Record<string, string> = {
  folio: "Folio",
  iva: "IVA",
  total: "Total",
  rut: "RUT",
};

const ERROR_MESSAGES: Record<string, string> = {
  DATE_RANGE_INVALID: "La fecha «desde» es posterior a la fecha «hasta».",
  PROJECT_NOT_FOUND: "El proyecto no existe o no tienes acceso a él.",
  FORBIDDEN: "No tienes acceso a esta organización.",
  INSUFFICIENT_SCOPE: "Tu cuenta no tiene permiso para esto. Pídeselo a un administrador.",
};

/** Roles whose value is an amount: a number is written with its thousands, unlike a folio. */
const AMOUNT_ROLES = ["neto", "iva", "exento", "otros_impuestos", "total"];
const MISSING_LABELS: Record<string, string> = { neto: "el neto", iva: "el IVA", exento: "el exento", total: "el total" };

/** This month and the two before it: the ones an accountant is closing. */
function recentMonths(): YearMonth[] {
  const now = new Date();
  const current = { year: now.getFullYear(), month: now.getMonth() + 1 };
  return [current, shiftMonth(current, -1), shiftMonth(current, -2)];
}

function periodText(from: string, to: string): string {
  if (!from && !to) return "todas las fechas";
  if (!to) return `desde el ${formatDateCL(from)}`;
  if (!from) return `hasta el ${formatDateCL(to)}`;
  return `del ${formatDateCL(from)} al ${formatDateCL(to)}`;
}

async function errorText(res: Response, fallback: string): Promise<string> {
  if (res.status === 429) return "Demasiadas solicitudes. Espera un momento e inténtalo de nuevo.";
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  const code = typeof body.detail === "string" ? body.detail : "";
  return ERROR_MESSAGES[code] ?? (code ? `${fallback} (${code})` : fallback);
}

function shownValue(role: string, value: unknown): string {
  if (value === null || value === undefined) return "sin dato";
  if (typeof value === "number" && AMOUNT_ROLES.includes(role)) return value.toLocaleString("es-CL");
  return typeof value === "object" ? JSON.stringify(value) : toShown(String(value));
}

function severityTone(severity: string): "danger" | "warn" | "neutral" {
  if (severity === "alta") return "danger";
  if (severity === "media") return "warn";
  return "neutral";
}

export default function TaxPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [applied, setApplied] = useState({ projectId: "", dateFrom: "", dateTo: "" });
  const [tab, setTab] = useState<Tab>("findings");
  const [reviewData, setReviewData] = useState<ReviewResult | null>(null);
  const [suppliersData, setSuppliersData] = useState<SuppliersResult | null>(null);
  const [bookScope, setBookScope] = useState<PurchaseBookScope | null>(null);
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
    void api(`/api/v1/projects?organization_id=${encodeURIComponent(orgId)}`).then(async (res) => {
      if (res.ok) setProjects((await res.json()) as Project[]);
    });
  }, [orgId]);

  const query = useCallback(
    (extra: Record<string, string> = {}) => {
      const params = new URLSearchParams({ organization_id: orgId, ...extra });
      if (applied.projectId) params.set("project_id", applied.projectId);
      if (applied.dateFrom) params.set("date_from", applied.dateFrom);
      if (applied.dateTo) params.set("date_to", applied.dateTo);
      return params.toString();
    },
    [orgId, applied],
  );

  const load = useCallback(async () => {
    if (!orgId) return;
    setBusy(true);
    setError(null);
    try {
      const path = tab === "findings" ? "review" : tab === "suppliers" ? "suppliers" : "purchase-book";
      const res = await api(`/api/v1/tax/cl/${path}?${query()}`);
      if (!res.ok) {
        setError(await errorText(res, "No se pudieron revisar los documentos. Prueba de nuevo en un momento."));
        return;
      }
      if (tab === "findings") setReviewData((await res.json()) as ReviewResult);
      else if (tab === "suppliers") setSuppliersData((await res.json()) as SuppliersResult);
      else setBookScope((await res.json()) as PurchaseBookScope);
    } catch {
      setError("No se pudo conectar con el servidor.");
    } finally {
      setBusy(false);
    }
  }, [orgId, tab, query]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  function applyFilters(e: FormEvent) {
    e.preventDefault();
    setApplied({ projectId, dateFrom, dateTo });
  }

  function pickPeriod(from: string, to: string) {
    setDateFrom(from);
    setDateTo(to);
    setApplied({ projectId, dateFrom: from, dateTo: to });
  }

  async function download(format: "csv" | "xlsx") {
    if (!orgId) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api(`/api/v1/tax/cl/export?${query({ format })}`);
      if (!res.ok) {
        setError(await errorText(res, "No se pudo exportar el libro de compras."));
        return;
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `libro_compras.${format}`;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      setError("No se pudo conectar con el servidor.");
    } finally {
      setBusy(false);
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

  const truncated =
    (tab === "findings"
      ? reviewData?.truncated
      : tab === "suppliers"
        ? suppliersData?.truncated
        : bookScope?.truncated) ?? false;

  const months = orgId ? recentMonths() : [];
  const isApplied = (from: string, to: string) => applied.dateFrom === from && applied.dateTo === to;
  // Dates that no button shows as pressed, and the project, are only told by the filter.
  const otherDates =
    !isApplied("", "") && !months.some((m) => isApplied(monthRange(m).from, monthRange(m).to));
  const filterCount = Number(otherDates) + Number(Boolean(applied.projectId));

  return (
    <AppShell current="tax" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader title="Impuestos" />

      <div className="stack">
        <section className="tax-period" aria-label="Qué documentos revisar">
          <div className="tax-months" role="group" aria-label="Mes de emisión">
            {months.map((m) => {
              const { from, to } = monthRange(m);
              return (
                <button key={from} type="button" aria-pressed={isApplied(from, to)} onClick={() => pickPeriod(from, to)}>
                  {m.year === months[0].year ? monthTitle(m).split(" ")[0] : monthTitle(m)}
                </button>
              );
            })}
            {orgId && (
              <button type="button" aria-pressed={isApplied("", "")} onClick={() => pickPeriod("", "")}>
                Todas las fechas
              </button>
            )}
          </div>
          <details>
            <summary>
              Filtrar
              {filterCount > 0 && <Badge tone="accent">{count(filterCount, "filtro puesto", "filtros puestos")}</Badge>}
            </summary>
            <form className="tax-filters" onSubmit={applyFilters} aria-label="Fechas y proyecto">
              <label>
                Desde
                <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
              </label>
              <label>
                Hasta
                <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
              </label>
              <label className="tax-project">
                Proyecto
                <select value={projectId} onChange={(e) => setProjectId(e.target.value)}>
                  <option value="">Todos</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
              <button type="submit" disabled={busy}>
                Revisar
              </button>
            </form>
          </details>
        </section>

        <div className="tabs" role="group" aria-label="Qué ver">
          {(
            [
              ["findings", "Lo que no cuadra"],
              ["suppliers", "Proveedores"],
              ["export", "Libro de compras"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              className={tab === id ? "active" : ""}
              aria-pressed={tab === id}
              onClick={() => setTab(id)}
            >
              {label}
            </button>
          ))}
        </div>

        {error && (
          <AlertBanner tone="danger" role="alert">
            {error}
          </AlertBanner>
        )}
        {truncated && (
          <AlertBanner tone="warn">
            Hay más de 5.000 documentos: se revisaron los más recientes. Elige un mes o un proyecto.
          </AlertBanner>
        )}

        <div aria-busy={busy} className="stack">
          {busy && tab === "findings" && !reviewData && <p>Revisando las facturas.</p>}
          {busy && tab === "suppliers" && !suppliersData && <p>Sumando por proveedor.</p>}

          {tab === "findings" && reviewData && (
            <FindingsView
              data={reviewData}
              all={isApplied("", "")}
              dates={otherDates ? periodText(applied.dateFrom, applied.dateTo) : ""}
            />
          )}
          {tab === "suppliers" && suppliersData && (
            <SuppliersView data={suppliersData} />
          )}
          {tab === "export" && (
            <section className="tax-book" aria-labelledby="tax-book-title">
              <h2 id="tax-book-title">
                {bookScope?.own_rut_configured
                  ? `${bookScope.documents_included === 1 ? "Entra" : "Entran"} ` +
                    `${bookScope.documents_included.toLocaleString("es-CL")} de ` +
                    count(bookScope.documents_reviewed, "documento", "documentos")
                  : "Libro de compras"}
              </h2>
              {bookScope && <PurchaseBookNotice scope={bookScope} />}
              <div className="toolbar">
                <button type="button" disabled={busy || !orgId} onClick={() => void download("xlsx")}>
                  Bajar en Excel
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={busy || !orgId}
                  onClick={() => void download("csv")}
                >
                  Bajar en CSV
                </button>
              </div>
              <details>
                <summary>Qué trae el archivo</summary>
                <p>
                  Una fila por documento: tipo, folio, fecha, RUT y razón social del emisor, exento, neto, IVA, total y el
                  documento de donde salió. Lo que parece una fórmula va como texto, para que la planilla no la ejecute.
                </p>
              </details>
            </section>
          )}
        </div>
      </div>
    </AppShell>
  );
}

function PurchaseBookNotice({ scope }: { scope: PurchaseBookScope }) {
  if (!scope.own_rut_configured) {
    return (
      <AlertBanner tone="warn">
        Falta el RUT de tu organización: el libro lleva todos los documentos tributarios ({scope.documents_included}),
        también los que no recibiste. Un dueño o administrador lo guarda en <Link href="/settings">Ajustes</Link>.
      </AlertBanner>
    );
  }
  const { receptor_mismatch, receptor_missing, receptor_invalid } = scope.excluded;
  const notOwnPurchase = scope.excluded.purchase_invoice_not_own ?? 0;
  const left = receptor_mismatch + receptor_missing + receptor_invalid + notOwnPurchase;
  return (
    <div className="stack tax-scope">
      <p>
        Los de tu RUT, <span className="printed">{scope.own_rut}</span>
      </p>
      {left > 0 && (
        <AlertBanner tone="warn">
          <strong>{left === 1 ? "Queda fuera 1" : `Quedan fuera ${left.toLocaleString("es-CL")}`}</strong>
          <ul>
            {receptor_mismatch > 0 && <li>{receptor_mismatch} con el RUT de otro receptor</li>}
            {receptor_missing > 0 && <li>{receptor_missing} sin RUT del receptor</li>}
            {receptor_invalid > 0 && <li>{receptor_invalid} con RUT del receptor no válido</li>}
            {notOwnPurchase > 0 && (
              <li>{count(notOwnPurchase, "factura de compra que no emitió", "facturas de compra que no emitió")} tu RUT</li>
            )}
          </ul>
          Corrige el RUT en cada documento.
        </AlertBanner>
      )}
    </div>
  );
}

function FindingsView({ data, all, dates }: { data: ReviewResult; all: boolean; dates: string }) {
  if (data.documents_reviewed === 0) {
    return (
      <EmptyState
        title="No hay facturas que revisar"
        description={
          all ? "Sube facturas, boletas o notas de crédito." : "Prueba con otro mes o con todas las fechas."
        }
        action={
          all ? (
            <Link href="/documents" className="btn btn-secondary">
              Subir documentos
            </Link>
          ) : undefined
        }
      />
    );
  }
  return (
    <section className="stack" aria-labelledby="tax-verdict">
      <div>
        <h2 id="tax-verdict">
          {data.findings.length === 0
            ? "Cuadra todo lo que se pudo revisar"
            : count(data.findings.length, "cosa no cuadra", "cosas no cuadran")}
        </h2>
        <p className="quiet">
          {count(data.documents_reviewed, "documento revisado", "documentos revisados")}
          {dates && `, ${dates}`}
        </p>
      </div>
      {data.findings.length > 0 && (
        <ul className="tax-findings">
          {data.findings.map((finding, idx) => (
            <li key={`${finding.type}-${idx}`}>
              <h3>
                <Badge tone={severityTone(finding.severity)}>{FINDING_LABELS[finding.type] ?? finding.type}</Badge>
              </h3>
              <div>
                <p>{finding.message}</p>
                <ul className="tax-papers">
                  {finding.documents.map((doc) => {
                    const page = doc.evidence.find((ev) => ev.page !== null)?.page;
                    return (
                      <li key={doc.document_id}>
                        <Link href={`/documents/${encodeURIComponent(doc.document_id)}${page ? `?page=${page}` : ""}`}>
                          {doc.filename}
                        </Link>
                        {page && <span className="quiet">página {page}</span>}
                      </li>
                    );
                  })}
                </ul>
                <details>
                  <summary>Ver los datos</summary>
                  <p className="quiet">Prioridad {finding.severity}</p>
                  <div className="tax-evidence">
                    {finding.documents.map((doc) => (
                      <div key={doc.document_id} className="tax-paper">
                        {finding.documents.length > 1 && <strong>{doc.filename}</strong>}
                        <dl>
                          {doc.evidence.map((ev) => (
                            <div key={`${ev.role}-${ev.field}`}>
                              <dt>{ev.label}</dt>
                              <dd>
                                <span className="printed">{shownValue(ev.role, ev.value)}</span>
                                {(ev.snippet || ev.page !== null) && (
                                  <span className="tax-source">
                                    {ev.snippet && <q className="printed">{ev.snippet}</q>}
                                    {ev.page !== null && (
                                      <Link href={`/documents/${encodeURIComponent(doc.document_id)}?page=${ev.page}`}>
                                        página {ev.page}
                                      </Link>
                                    )}
                                  </span>
                                )}
                              </dd>
                            </div>
                          ))}
                        </dl>
                      </div>
                    ))}
                  </div>
                </details>
              </div>
            </li>
          ))}
        </ul>
      )}
      {data.not_evaluable.length > 0 && (
        <details className="tax-unchecked">
          <summary>
            {count(data.not_evaluable.length, "comprobación no se pudo hacer", "comprobaciones no se pudieron hacer")}
          </summary>
          <p className="quiet">Completa el dato en el documento.</p>
          <ul className="clean-list">
            {data.not_evaluable.map((item, idx) => (
              <li key={`${item.document_id}-${item.check}-${idx}`}>
                <Link href={`/documents/${encodeURIComponent(item.document_id)}`}>{item.filename}</Link>
                <span>
                  {CHECK_LABELS[item.check] ?? item.check}: {item.reason}
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

function SuppliersView({ data }: { data: SuppliersResult }) {
  if (data.suppliers.length === 0) {
    return (
      <EmptyState
        title="No hay proveedores que sumar"
        description="Ningún documento trae un RUT de emisor válido. Prueba con otro mes o revísalo en cada uno."
      />
    );
  }
  const foreignTotal = data.documents_foreign_currency ?? 0;
  const noRut = data.documents_without_valid_issuer_rut;
  const left = foreignTotal + noRut;
  return (
    <section className="stack" aria-labelledby="tax-suppliers-title">
      <h2 id="tax-suppliers-title">{count(data.suppliers.length, "proveedor", "proveedores")}</h2>
      {left > 0 && (
        <details className="tax-unchecked">
          <summary>{count(left, "documento fuera de la suma en pesos", "documentos fuera de la suma en pesos")}</summary>
          <ul className="tax-left">
            {noRut > 0 && <li>{noRut} sin RUT de emisor válido</li>}
            {foreignTotal > 0 && <li>{foreignTotal} en otra moneda, sin convertir: va aparte en cada proveedor</li>}
          </ul>
        </details>
      )}
      <div className="table-wrap" tabIndex={0} role="region" aria-label="Tabla de proveedores">
        <table className="tax-suppliers">
          <thead>
            <tr>
              <th scope="col">Proveedor</th>
              <th scope="col">Documentos</th>
              <th scope="col">Exento</th>
              <th scope="col">Neto</th>
              <th scope="col">IVA</th>
              <th scope="col">Total</th>
            </tr>
          </thead>
          <tbody>
            {data.suppliers.map((s) => {
              const missing = Object.entries(s.missing)
                .filter(([, n]) => n > 0)
                .map(([role, n]) => `${MISSING_LABELS[role] ?? role} en ${n}`);
              const foreign = Object.entries(s.foreign_currency ?? {}).map(
                ([currency, f]) => `${f.documents} en ${currency}, total ${f.total.toLocaleString("es-CL")} ${currency}`,
              );
              return (
                <tr key={s.emisor_rut}>
                  <th scope="row">
                    {s.razon_social ?? "Sin razón social"}
                    <span className="printed">{s.emisor_rut}</span>
                  </th>
                  <td>
                    <span className="tabular">{s.documents.toLocaleString("es-CL")}</span>
                    <span className="tax-unit"> {s.documents === 1 ? "documento" : "documentos"}</span>
                    {s.credit_notes > 0 && (
                      <span className="tax-extra">
                        Resta {count(s.credit_notes, "nota de crédito", "notas de crédito")}
                      </span>
                    )}
                    {s.date_from && (
                      <span className="quiet tax-extra">
                        {s.date_from === s.date_to
                          ? formatDateCL(s.date_from)
                          : `${formatDateCL(s.date_from)} al ${formatDateCL(s.date_to)}`}
                      </span>
                    )}
                    {foreign.length > 0 && <span className="quiet tax-extra">Aparte, {foreign.join("; ")}</span>}
                    {missing.length > 0 && <span className="tax-extra tax-missing">Falta {missing.join(", ")}</span>}
                  </td>
                  <td className="tabular" data-label="Exento">
                    {formatCLP(s.exento)}
                  </td>
                  <td className="tabular" data-label="Neto">
                    {formatCLP(s.neto)}
                  </td>
                  <td className="tabular" data-label="IVA">
                    {formatCLP(s.iva)}
                  </td>
                  <td className="tabular" data-label="Total">
                    {formatCLP(s.total)}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

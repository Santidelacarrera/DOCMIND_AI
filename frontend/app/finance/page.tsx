"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { PenTick } from "../../components/PenMark";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import {
  buildChart,
  filtersError,
  financeErrorMessage,
  financeQuery,
  formatShare,
  monthLabel,
  type FinanceFilters,
  type FinanceSummary,
  type Outlier,
} from "../../lib/finance";
import { monthOf, monthTitle } from "../../lib/calendar";
import { count, fieldLabel } from "../../lib/fieldLabels";
import { formatCLP, formatDateCL, formatNumberCL, formatRutCL } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import "./finance.css";

type Project = { id: string; name: string };

/** To pick the amount by name; any other is typed as it is written in Datos a extraer. */
const AMOUNT_FIELDS = ["monto_total", "monto_neto", "monto_iva", "monto_exento"];

const EMPTY_FILTERS: FinanceFilters = { dateFrom: "", dateTo: "", projectId: "", field: "" };

/** "2026-10" as "octubre de 2026", inside a sentence. */
function monthName(key: string): string {
  const month = monthOf(`${key}-01`);
  return month ? monthTitle(month).toLowerCase() : key;
}

async function readError(res: Response): Promise<string> {
  let detail: unknown = null;
  try {
    detail = ((await res.json()) as { detail?: unknown }).detail;
  } catch {
    // body is not JSON
  }
  return financeErrorMessage(res.status, detail);
}

/** Bars in percentages of the plot, so the labels stay at reading size on a phone. */
function MonthlyChart({ summary }: { summary: FinanceSummary }) {
  const rows = summary.monthly;
  const chart = buildChart(rows, 1000, 100, 0);
  const step = Math.ceil(rows.length / 12);
  const label = `Total por mes en pesos chilenos, ${count(rows.length, "mes", "meses")}, máximo ${formatCLP(chart.max)}`;
  return (
    <figure className="finance-chart">
      <div className="finance-plot">
        {chart.ticks.map((t) => (
          <span key={t.value} className="finance-tick tabular" aria-hidden="true" style={{ top: `${t.y}%` }}>
            {formatCLP(t.value)}
          </span>
        ))}
        <svg viewBox="0 0 1000 100" preserveAspectRatio="none" role="img" aria-label={label}>
          {chart.ticks.map((t) => (
            <line key={t.value} className="finance-rule" x1={0} x2={1000} y1={t.y} y2={t.y} />
          ))}
          {chart.bars.map((bar) => (
            <rect key={bar.key} className="finance-bar" x={bar.x} y={bar.y} width={bar.width} height={bar.height}>
              <title>{`${bar.label}: ${formatCLP(bar.value)}`}</title>
            </rect>
          ))}
          <line className="finance-base" x1={0} x2={1000} y1={chart.baseline} y2={chart.baseline} />
        </svg>
      </div>
      <div className={rows.length > 8 ? "finance-months finance-many" : "finance-months"} aria-hidden="true">
        {chart.bars.map((bar, i) => {
          const [month, year] = bar.label.split(" ");
          return (
            <span key={bar.key}>
              {i % step === 0 && month}
              {(i === 0 || (month === "ene" && i % step === 0)) && <small>{year}</small>}
            </span>
          );
        })}
      </div>
      <figcaption>
        <details>
          <summary>Ver mes a mes</summary>
          <div className="table-wrap" tabIndex={0} role="region" aria-label="Montos por mes">
            <table className="finance-by-month">
              <thead>
                <tr>
                  <th scope="col">Mes</th>
                  <th scope="col">Documentos</th>
                  <th scope="col">Total</th>
                  <th scope="col">Promedio</th>
                  <th scope="col">Mediana</th>
                  <th scope="col">Más bajo</th>
                  <th scope="col">Más alto</th>
                  <th scope="col">Por confirmar</th>
                  <th scope="col">Corregidos</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((m) => (
                  <tr key={m.month}>
                    <th scope="row">{monthLabel(m.month)}</th>
                    <td className="tabular">{formatNumberCL(m.count)}</td>
                    <td className="tabular">{formatCLP(m.total)}</td>
                    <td className="tabular">{formatCLP(m.mean)}</td>
                    <td className="tabular">{formatCLP(m.median)}</td>
                    <td className="tabular">{formatCLP(m.min)}</td>
                    <td className="tabular">{formatCLP(m.max)}</td>
                    <td className="tabular">{formatNumberCL(m.low_confidence)}</td>
                    <td className="tabular">{formatNumberCL(m.corrected)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      </figcaption>
    </figure>
  );
}

/** The foot of an invoice: what adds, what subtracts, and the total under the line. */
function Totals({ summary }: { summary: FinanceSummary }) {
  const { kpis } = summary;
  return (
    <section className="finance-foot" aria-label="Total">
      <dl>
        {kpis.credit_notes > 0 && (
          <>
            <div>
              <dt>{count(kpis.count - kpis.credit_notes, "documento", "documentos")}</dt>
              <dd className="tabular">{formatCLP(kpis.total - kpis.credit_notes_total)}</dd>
            </div>
            <div>
              <dt>{count(kpis.credit_notes, "nota de crédito", "notas de crédito")}</dt>
              <dd className="tabular">{formatCLP(kpis.credit_notes_total)}</dd>
            </div>
          </>
        )}
        <div className="finance-total">
          <dt>Total</dt>
          <dd className="tabular">{formatCLP(kpis.total)}</dd>
        </div>
      </dl>
      {kpis.low_confidence > 0 && (
        <p>
          <Link href="/review">
            <Badge tone="warn">{count(kpis.low_confidence, "monto por confirmar", "montos por confirmar")}</Badge>
          </Link>
        </p>
      )}
      <LeftOut summary={summary} />
    </section>
  );
}

/** That something is missing from the total is always in view; which documents and why, under the fold. */
function LeftOut({ summary }: { summary: FinanceSummary }) {
  const { excluded, undated, kpis, monthly, distribution } = summary;
  const top = monthly.length > 1 ? monthly.reduce((best, m) => (m.total > best.total ? m : best)) : null;
  const reasons = [
    excluded.not_clp > 0 && `${count(excluded.not_clp, "tiene", "tienen")} un monto que no se pudo leer en pesos`,
    excluded.foreign_currency > 0 && `${count(excluded.foreign_currency, "está", "están")} en otra moneda`,
    excluded.ambiguous > 0 &&
      `${count(excluded.ambiguous, "trae", "traen")} varios montos y ninguno dice cuál es el total`,
    excluded.outside_date_range > 0 &&
      `${count(excluded.outside_date_range, "tiene", "tienen")} fecha de emisión fuera del rango`,
    !undated.included && undated.count > 0 && `${count(undated.count, "no tiene", "no tienen")} fecha`,
  ].filter((r): r is string => Boolean(r));
  const out =
    excluded.not_clp +
    excluded.foreign_currency +
    excluded.ambiguous +
    excluded.outside_date_range +
    (undated.included ? 0 : undated.count);
  if (out === 0 && kpis.count === 0) return null;
  return (
    <>
      {out > 0 && <p>{count(out, "documento quedó", "documentos quedaron")} fuera de la suma</p>}
      <details>
        <summary>{kpis.count > 0 ? "Cómo se sumó" : "Ver por qué"}</summary>
        {reasons.length > 0 && (
          <>
            {kpis.count > 0 && <p>Fuera de la suma:</p>}
            <ul>
              {reasons.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          </>
        )}
        {kpis.count > 0 && (
          <>
            <p>En pesos, con un monto por documento.</p>
            {undated.included && undated.count > 0 && (
              <p>
                {count(undated.count, "documento sin fecha suma", "documentos sin fecha suman")}{" "}
                <span className="printed">{formatCLP(undated.total)}</span>: no {undated.count === 1 ? "está" : "están"} en el
                gráfico.
              </p>
            )}
            {kpis.corrected > 0 && (
              <p className="finance-by-hand">
                <PenTick seed="finance" />
                {count(kpis.corrected, "monto corregido", "montos corregidos")} a mano
              </p>
            )}
            <dl>
              {top && top.total > 0 && (
                <div>
                  <dt>Mes más alto, {monthName(top.month)}</dt>
                  <dd className="tabular">{formatCLP(top.total)}</dd>
                </div>
              )}
              <div>
                <dt>Promedio</dt>
                <dd className="tabular">{formatCLP(kpis.mean)}</dd>
              </div>
              <div>
                <dt>Mediana</dt>
                <dd className="tabular">{formatCLP(kpis.median)}</dd>
              </div>
              <div>
                <dt>Monto más alto</dt>
                <dd className="tabular">{formatCLP(kpis.max)}</dd>
              </div>
              <div>
                <dt>Monto más bajo</dt>
                <dd className="tabular">{formatCLP(kpis.min)}</dd>
              </div>
            </dl>
            {distribution.upper_fence !== null && (
              <p>Fuera de lo habitual: a más de 1,5 veces el rango intercuartílico.</p>
            )}
          </>
        )}
      </details>
    </>
  );
}

export default function FinancePage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [draft, setDraft] = useState<FinanceFilters>(EMPTY_FILTERS);
  const [filters, setFilters] = useState<FinanceFilters>(EMPTY_FILTERS);
  const [summary, setSummary] = useState<FinanceSummary | null>(null);
  const [outliers, setOutliers] = useState<Outlier[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState<"" | "csv" | "xlsx">("");
  const [exportError, setExportError] = useState<string | null>(null);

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

  const load = useCallback(async () => {
    if (!orgId) return;
    setLoading(true);
    setError(null);
    try {
      const [sRes, oRes] = await Promise.all([
        api(`/api/v1/finance/summary?${financeQuery(orgId, filters)}`),
        api(`/api/v1/finance/outliers?${financeQuery(orgId, filters)}`),
      ]);
      if (!sRes.ok) {
        setSummary(null);
        setOutliers([]);
        setError(await readError(sRes));
        return;
      }
      setSummary((await sRes.json()) as FinanceSummary);
      if (oRes.ok) {
        setOutliers(((await oRes.json()) as { outliers: Outlier[] }).outliers);
      } else {
        setOutliers([]);
        setError(await readError(oRes));
      }
    } catch {
      setError("No se pudo conectar con el servidor.");
    } finally {
      setLoading(false);
    }
  }, [orgId, filters]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  function apply(event: FormEvent) {
    event.preventDefault();
    const problem = filtersError(draft);
    if (problem) {
      setError(problem);
      return;
    }
    setFilters({ ...draft });
  }

  function clear() {
    setDraft(EMPTY_FILTERS);
    setFilters(EMPTY_FILTERS);
  }

  async function download(format: "csv" | "xlsx") {
    if (!orgId) return;
    setExporting(format);
    setExportError(null);
    try {
      const res = await api(`/api/v1/finance/export?${financeQuery(orgId, filters, { format })}`);
      if (!res.ok) {
        setExportError(await readError(res));
        return;
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `finanzas.${format}`;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      setExportError("No se pudo descargar el archivo.");
    } finally {
      setExporting("");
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

  const kpis = summary?.kpis;
  const filterCount = Object.values(filters).filter(Boolean).length;
  const filtering = filterCount > 0;
  const fences = summary?.distribution;

  return (
    <AppShell current="finance" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        title="Finanzas"
        actions={
          <>
            <button
              type="button"
              className="btn-secondary"
              disabled={!orgId || exporting !== ""}
              onClick={() => void download("xlsx")}
            >
              {exporting === "xlsx" ? "Exportando" : "Exportar a Excel"}
            </button>
            <button
              type="button"
              className="btn-ghost"
              aria-label="Exportar CSV"
              disabled={!orgId || exporting !== ""}
              onClick={() => void download("csv")}
            >
              {exporting === "csv" ? "Exportando" : "CSV"}
            </button>
          </>
        }
      />

      {exportError && (
        <AlertBanner tone="danger" role="alert">
          {exportError}
        </AlertBanner>
      )}

      <div className="stack">
        <details className="finance-filters">
          <summary>
            Filtrar
            {filtering && <Badge tone="accent">{count(filterCount, "filtro puesto", "filtros puestos")}</Badge>}
          </summary>
          <form onSubmit={apply} aria-label="Qué documentos sumar">
            <label>
              Desde
              <input
                type="date"
                value={draft.dateFrom}
                onChange={(e) => setDraft((d) => ({ ...d, dateFrom: e.target.value }))}
              />
            </label>
            <label>
              Hasta
              <input
                type="date"
                value={draft.dateTo}
                onChange={(e) => setDraft((d) => ({ ...d, dateTo: e.target.value }))}
              />
            </label>
            <label>
              Proyecto
              <select value={draft.projectId} onChange={(e) => setDraft((d) => ({ ...d, projectId: e.target.value }))}>
                <option value="">Todos</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Monto, como en Datos a extraer
              <input
                type="text"
                placeholder="El total"
                maxLength={64}
                list="finance-fields"
                value={draft.field}
                onChange={(e) => setDraft((d) => ({ ...d, field: e.target.value }))}
              />
              <datalist id="finance-fields">
                {AMOUNT_FIELDS.map((f) => (
                  <option key={f} value={f}>
                    {fieldLabel(f)}
                  </option>
                ))}
              </datalist>
            </label>
            <div className="toolbar">
              <button type="submit" disabled={loading}>
                Sumar
              </button>
              {filtering && (
                <button type="button" className="btn-ghost" onClick={clear} disabled={loading}>
                  Quitar filtros
                </button>
              )}
            </div>
          </form>
        </details>

        {error && (
          <AlertBanner tone="danger" role="alert">
            {error}
          </AlertBanner>
        )}

        <div aria-busy={loading} aria-live="polite" className="stack finance-results">
          {loading && !summary && <p>Sumando los montos.</p>}

          {summary?.truncated && (
            <AlertBanner tone="warn">
              Solo se sumaron los documentos más recientes. Acota las fechas o elige un proyecto para sumarlos todos.
            </AlertBanner>
          )}

          {summary && kpis && kpis.count === 0 && !loading && (
            <>
              <EmptyState
                title={filtering ? "Nada que sumar con esos filtros" : "Todavía no hay montos que sumar"}
                description={
                  filtering
                    ? "Amplía las fechas o quita un filtro."
                    : "Aparecen al leer una factura con su total en pesos."
                }
                action={
                  filtering ? undefined : (
                    <Link href="/documents" className="btn btn-secondary">
                      Subir documentos
                    </Link>
                  )
                }
              />
              <div className="finance-foot">
                <LeftOut summary={summary} />
              </div>
            </>
          )}

          {summary && kpis && kpis.count > 0 && (
            <>
              <div className="finance-top">
                <section className="stack" aria-labelledby="finance-monthly">
                  <h2 id="finance-monthly">
                    {filters.field ? `${fieldLabel(filters.field.trim())} por mes` : "Total por mes"}
                  </h2>
                  {summary.monthly.length === 0 ? (
                    <EmptyState
                      title="No hay fechas para ordenar por mes"
                      description="Escribe la fecha de emisión en cada documento."
                    />
                  ) : (
                    <MonthlyChart summary={summary} />
                  )}
                </section>
                <Totals summary={summary} />
              </div>

              <section className="stack" aria-labelledby="finance-suppliers">
                <h2 id="finance-suppliers">
                  {summary.top_suppliers.length >= 10 ? "Los 10 proveedores con más monto" : "Proveedores"}
                </h2>
                {summary.top_suppliers.length === 0 ? (
                  <EmptyState
                    title="No se sabe a quién se le compró"
                    description="Ningún documento trae un RUT de emisor que se pueda leer."
                  />
                ) : (
                  <div className="table-wrap">
                    <table className="finance-suppliers">
                      <thead>
                        <tr>
                          <th scope="col">Proveedor</th>
                          <th scope="col">Documentos</th>
                          <th scope="col">Parte</th>
                          <th scope="col">Total</th>
                        </tr>
                      </thead>
                      <tbody>
                        {summary.top_suppliers.map((s) => (
                          <tr key={s.rut}>
                            <th scope="row">
                              {s.name ?? "Sin razón social"}
                              <span className="printed">{formatRutCL(s.rut)}</span>
                            </th>
                            <td>
                              <span>
                                <span className="tabular">{formatNumberCL(s.count)}</span>
                                <span className="finance-unit"> {s.count === 1 ? "documento" : "documentos"}</span>
                              </span>
                              {s.corrected > 0 && (
                                <span title={`${count(s.corrected, "corregido", "corregidos")} a mano`}>
                                  <PenTick seed={s.rut} label={`${count(s.corrected, "corregido", "corregidos")} a mano`} />
                                </span>
                              )}
                              {s.low_confidence > 0 && (
                                <Badge tone="warn">{`${formatNumberCL(s.low_confidence)} por confirmar`}</Badge>
                              )}
                            </td>
                            <td className="tabular">{formatShare(s.share)}</td>
                            <td className="tabular">{formatCLP(s.total)}</td>
                          </tr>
                        ))}
                        {summary.unidentified_supplier.count > 0 && (
                          <tr className="finance-unknown">
                            <th scope="row">Sin proveedor</th>
                            <td>
                              <span>
                                <span className="tabular">{formatNumberCL(summary.unidentified_supplier.count)}</span>
                                <span className="finance-unit">
                                  {" "}
                                  {summary.unidentified_supplier.count === 1 ? "documento" : "documentos"}
                                </span>
                              </span>
                            </td>
                            <td />
                            <td className="tabular">{formatCLP(summary.unidentified_supplier.total)}</td>
                          </tr>
                        )}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>

              <section className="stack" aria-labelledby="finance-outliers">
                <div>
                  <h2 id="finance-outliers">Montos fuera de lo habitual</h2>
                  {fences && fences.upper_fence !== null && (
                    <p className="quiet">
                      Lo habitual{" "}
                      {(fences.lower_fence ?? 0) > 0
                        ? `va de ${formatCLP(fences.lower_fence)} a ${formatCLP(fences.upper_fence)}`
                        : `llega hasta ${formatCLP(fences.upper_fence)}`}
                    </p>
                  )}
                </div>
                {fences?.upper_fence === null ? (
                  <p>Se necesitan al menos cuatro documentos.</p>
                ) : outliers.length === 0 ? (
                  <p>Ninguno.</p>
                ) : (
                  <ul className="finance-odd">
                    {outliers.map((o) => (
                      <li key={o.document_id}>
                        <div>
                          <Link href={`/documents/${encodeURIComponent(o.document_id)}`}>{o.filename}</Link>
                          <span className="quiet">
                            {[
                              o.supplier_name ?? (o.supplier_rut ? `RUT ${formatRutCL(o.supplier_rut)}` : ""),
                              o.date ? formatDateCL(o.date) : "sin fecha",
                            ]
                              .filter(Boolean)
                              .join(", ")}
                          </span>
                        </div>
                        <span className="finance-odd-notes">
                          {o.low_confidence && <Badge tone="warn">Sin confirmar</Badge>}
                          {o.corrected && (
                            <span title="Corregido a mano">
                              <PenTick seed={o.document_id} label="Corregido a mano" />
                            </span>
                          )}
                          {o.direction === "low" && <span>Muy bajo</span>}
                        </span>
                        <span className="finance-odd-amount">
                          {fieldLabel(o.field) !== "Total" && <span className="quiet">{fieldLabel(o.field)}</span>}
                          <strong className="printed">{formatCLP(o.amount)}</strong>
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </>
          )}
        </div>
      </div>
    </AppShell>
  );
}

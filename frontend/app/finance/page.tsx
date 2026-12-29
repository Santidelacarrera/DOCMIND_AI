"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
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
import { formatCLP, formatDateCL, formatNumberCL, formatRutCL } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";

type Project = { id: string; name: string };

const EMPTY_FILTERS: FinanceFilters = { dateFrom: "", dateTo: "", projectId: "", field: "" };

async function readError(res: Response): Promise<string> {
  let detail: unknown = null;
  try {
    detail = ((await res.json()) as { detail?: unknown }).detail;
  } catch {
    // body is not JSON
  }
  return financeErrorMessage(res.status, detail);
}

function MonthlyChart({ summary }: { summary: FinanceSummary }) {
  const chart = buildChart(summary.monthly);
  const label = `Total mensual en pesos chilenos, ${summary.monthly.length} meses, máximo ${formatCLP(chart.max)}`;
  return (
    <figure style={{ margin: 0 }}>
      <svg
        viewBox={`0 0 ${chart.width} ${chart.height}`}
        role="img"
        aria-label={label}
        style={{ width: "100%", height: "auto", display: "block" }}
      >
        <title>{label}</title>
        {chart.ticks.map((t) => (
          <g key={t.value}>
            <line x1={28} x2={chart.width - 28} y1={t.y} y2={t.y} stroke="#E2E8F0" strokeWidth={1} />
            <text x={30} y={t.y - 3} fontSize="9" fill="#64748B">
              {formatCLP(t.value)}
            </text>
          </g>
        ))}
        <line x1={28} x2={chart.width - 28} y1={chart.baseline} y2={chart.baseline} stroke="#94A3B8" />
        {chart.bars.map((bar) => (
          <g key={bar.key}>
            <rect x={bar.x} y={bar.y} width={bar.width} height={bar.height} rx={2} fill="#1E40AF">
              <title>{`${bar.label}: ${formatCLP(bar.value)}`}</title>
            </rect>
            {chart.bars.length <= 18 && (
              <text x={bar.x + bar.width / 2} y={chart.height - 8} textAnchor="middle" fontSize="9" fill="#64748B">
                {bar.label}
              </text>
            )}
          </g>
        ))}
      </svg>
      <figcaption>
        <details>
          <summary>Ver la tabla del gráfico</summary>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">Mes</th>
                  <th scope="col">Documentos</th>
                  <th scope="col">Total</th>
                  <th scope="col">Promedio</th>
                  <th scope="col">Mediana</th>
                  <th scope="col">Mínimo</th>
                  <th scope="col">Máximo</th>
                  <th scope="col">Baja confianza</th>
                  <th scope="col">Corregidos</th>
                </tr>
              </thead>
              <tbody>
                {summary.monthly.map((m) => (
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
  const excluded = summary?.excluded;
  const excludedTotal = excluded
    ? excluded.not_clp + excluded.ambiguous + excluded.foreign_currency + excluded.outside_date_range
    : 0;

  return (
    <AppShell current="finance" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Estadísticas de valores extraídos"
        title="Panel financiero"
        description="Montos en pesos chilenos (CLP) leídos de la última extracción de cada documento visible: un monto por documento (su total), por mes y por proveedor, con los valores de baja confianza y los corregidos a mano."
        actions={
          <>
            <button
              type="button"
              className="btn-secondary"
              disabled={!orgId || exporting !== ""}
              onClick={() => void download("csv")}
            >
              {exporting === "csv" ? "Exportando…" : "Exportar CSV"}
            </button>
            <button
              type="button"
              className="btn-secondary"
              disabled={!orgId || exporting !== ""}
              onClick={() => void download("xlsx")}
            >
              {exporting === "xlsx" ? "Exportando…" : "Exportar Excel"}
            </button>
          </>
        }
      />

      {exportError && (
        <AlertBanner tone="danger" role="alert">
          {exportError}
        </AlertBanner>
      )}

      <section className="panel" aria-label="Filtros del panel financiero">
        <form onSubmit={apply} style={{ gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))", alignItems: "end" }}>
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
              <option value="">Todos los proyectos visibles</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Campo de monto (opcional)
            <input
              type="text"
              placeholder="total_amount"
              maxLength={64}
              value={draft.field}
              onChange={(e) => setDraft((d) => ({ ...d, field: e.target.value }))}
            />
          </label>
          <div className="toolbar">
            <button type="submit" className="btn" disabled={loading}>
              Aplicar filtros
            </button>
            <button type="button" className="btn-secondary" onClick={clear} disabled={loading}>
              Limpiar
            </button>
          </div>
        </form>
      </section>

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}

      <div aria-busy={loading} aria-live="polite" className="stack">
        {loading && !summary && <p>Cargando el panel financiero…</p>}

        {summary?.truncated && (
          <AlertBanner tone="warn">
            Hay más documentos que el tope de lectura: estas cifras cubren solo los más recientes. Acota el
            rango de fechas o el proyecto para ver cifras completas.
          </AlertBanner>
        )}

        {summary && kpis && kpis.count === 0 && !loading && (
          <EmptyState
            title="Sin montos para mostrar"
            description="No hay documentos visibles con un monto en pesos chilenos para estos filtros. Procesa documentos con un campo de total (por ejemplo total_amount o monto_total) o amplía el rango."
          />
        )}

        {summary && kpis && kpis.count > 0 && (
          <>
            <section className="stats-grid" aria-label="Indicadores">
              <div className="stat-card">
                <small>Total (CLP)</small>
                <strong>{formatCLP(kpis.total)}</strong>
                <span className="stat-meta">
                  {formatNumberCL(kpis.count)} documentos
                  {kpis.credit_notes > 0 &&
                    ` · ${formatNumberCL(kpis.credit_notes)} nota(s) de crédito restan ${formatCLP(-kpis.credit_notes_total)}`}
                </span>
              </div>
              <div className="stat-card">
                <small>Promedio</small>
                <strong>{formatCLP(kpis.mean)}</strong>
                <span className="stat-meta">Mediana {formatCLP(kpis.median)}</span>
              </div>
              <div className="stat-card">
                <small>Máximo</small>
                <strong>{formatCLP(kpis.max)}</strong>
                <span className="stat-meta">Mínimo {formatCLP(kpis.min)}</span>
              </div>
              <div className="stat-card">
                <small>Baja confianza</small>
                <strong>{formatNumberCL(kpis.low_confidence)}</strong>
                <span className="stat-meta">
                  Bajo {formatNumberCL(summary.low_confidence_threshold)} sin revisar
                </span>
              </div>
              <div className="stat-card">
                <small>Corregidos a mano</small>
                <strong>{formatNumberCL(kpis.corrected)}</strong>
                <span className="stat-meta">Valor distinto al del modelo</span>
              </div>
            </section>

            {(excludedTotal > 0 || summary.undated.count > 0) && (
              <AlertBanner tone="neutral">
                {summary.undated.count > 0 &&
                  `${formatNumberCL(summary.undated.count)} documento(s) sin fecha suman ${formatCLP(summary.undated.total)} (incluidos en el total, no en el gráfico). `}
                {excludedTotal > 0 &&
                  `No suman: ${formatNumberCL(excluded?.not_clp ?? 0)} con monto no legible como CLP, ${formatNumberCL(excluded?.foreign_currency ?? 0)} en otra moneda, ${formatNumberCL(excluded?.ambiguous ?? 0)} con montos ambiguos sin total y ${formatNumberCL(excluded?.outside_date_range ?? 0)} con fecha de emisión fuera del rango.`}
              </AlertBanner>
            )}

            <section className="panel stack" aria-labelledby="finance-monthly">
              <div className="section-head">
                <h2 id="finance-monthly">Serie mensual</h2>
                <Badge tone="accent">CLP</Badge>
              </div>
              {summary.monthly.length === 0 ? (
                <EmptyState
                  title="Sin documentos con fecha"
                  description="Ningún documento de estos filtros tiene una fecha extraída."
                />
              ) : (
                <MonthlyChart summary={summary} />
              )}
            </section>

            <section className="panel stack" aria-labelledby="finance-suppliers">
              <div className="section-head">
                <h2 id="finance-suppliers">Principales proveedores</h2>
              </div>
              {summary.top_suppliers.length === 0 ? (
                <EmptyState
                  title="Sin proveedores identificados"
                  description="Ningún documento tiene un RUT de emisor o proveedor extraído."
                />
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th scope="col">Proveedor</th>
                        <th scope="col">RUT</th>
                        <th scope="col">Documentos</th>
                        <th scope="col">Total</th>
                        <th scope="col">Participación</th>
                        <th scope="col">Baja confianza</th>
                        <th scope="col">Corregidos</th>
                      </tr>
                    </thead>
                    <tbody>
                      {summary.top_suppliers.map((s) => (
                        <tr key={s.rut}>
                          <td>{s.name ?? "—"}</td>
                          <td className="tabular">{formatRutCL(s.rut)}</td>
                          <td className="tabular">{formatNumberCL(s.count)}</td>
                          <td className="tabular">{formatCLP(s.total)}</td>
                          <td className="tabular">{formatShare(s.share)}</td>
                          <td className="tabular">{formatNumberCL(s.low_confidence)}</td>
                          <td className="tabular">{formatNumberCL(s.corrected)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {summary.unidentified_supplier.count > 0 && (
                <p style={{ fontSize: 13 }}>
                  {formatNumberCL(summary.unidentified_supplier.count)} documento(s) sin proveedor identificado suman{" "}
                  {formatCLP(summary.unidentified_supplier.total)}.
                </p>
              )}
            </section>

            <section className="panel stack" aria-labelledby="finance-outliers">
              <div className="section-head">
                <h2 id="finance-outliers">Valores atípicos</h2>
                {summary.distribution.upper_fence !== null && (
                  <span style={{ fontSize: 12 }}>
                    Fuera de {formatCLP(summary.distribution.lower_fence)} a {formatCLP(summary.distribution.upper_fence)}{" "}
                    (1,5 × rango intercuartílico)
                  </span>
                )}
              </div>
              {summary.distribution.upper_fence === null ? (
                <p style={{ fontSize: 13 }}>Se necesitan al menos cuatro documentos para detectar valores atípicos.</p>
              ) : outliers.length === 0 ? (
                <p style={{ fontSize: 13 }}>Ningún monto queda fuera del rango esperado.</p>
              ) : (
                <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
                  {outliers.map((o) => (
                    <li key={o.document_id} className="card">
                      <Link href={`/documents/${encodeURIComponent(o.document_id)}`} style={{ color: "var(--accent)" }}>
                        {o.filename}
                      </Link>{" "}
                      <strong className="tabular">{formatCLP(o.amount)}</strong>{" "}
                      <Badge tone={o.direction === "high" ? "danger" : "warn"}>
                        {o.direction === "high" ? "Muy alto" : "Muy bajo"}
                      </Badge>{" "}
                      {o.low_confidence && <Badge tone="warn">Baja confianza</Badge>}{" "}
                      {o.corrected && <Badge tone="ok">Corregido</Badge>}
                      <div style={{ fontSize: 12 }}>
                        Campo <code>{o.field}</code> · {o.date ? formatDateCL(o.date) : "sin fecha"}
                        {o.supplier_rut ? ` · RUT ${formatRutCL(o.supplier_rut)}` : ""}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </>
        )}
      </div>
    </AppShell>
  );
}

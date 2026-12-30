"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { formatCLP, formatDateCL } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";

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
  iva_descuadre: "IVA no cuadra",
  iva_en_exento: "Exento con IVA",
  total_descuadre: "Total no cuadra",
  rut_invalido: "RUT inválido",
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
  INSUFFICIENT_SCOPE: "Tu credencial no tiene el permiso necesario.",
};

async function errorText(res: Response, fallback: string): Promise<string> {
  if (res.status === 429) return "Demasiadas solicitudes. Espera un momento e inténtalo de nuevo.";
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  const code = typeof body.detail === "string" ? body.detail : "";
  return ERROR_MESSAGES[code] ?? (code ? `${fallback} (${code})` : fallback);
}

function shownValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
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
        setError(await errorText(res, "No se pudo cargar la revisión tributaria."));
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

  return (
    <AppShell current="tax" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Tributario chileno"
        title="Revisión de DTE"
        description="Folios repetidos por emisor, cuadratura de IVA y total, RUT inválidos y totales por proveedor, sobre los valores extraídos de tus documentos. Cada hallazgo muestra la página y el fragmento que lo respalda."
      />

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}
      {truncated && (
        <AlertBanner tone="warn">
          Hay más de 5.000 documentos con estos filtros: se revisaron los más recientes. Acota por fecha o proyecto.
        </AlertBanner>
      )}

      <section className="panel stack">
        <form className="toolbar" onSubmit={applyFilters} aria-label="Filtros">
          <label>
            Proyecto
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
            Emitidos desde
            <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
          </label>
          <label>
            Hasta
            <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
          </label>
          <button type="submit" disabled={busy}>
            Aplicar filtros
          </button>
        </form>

        <div className="tabs" role="tablist" style={{ padding: "0 0 10px" }}>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "findings"}
            className={tab === "findings" ? "active" : ""}
            onClick={() => setTab("findings")}
          >
            Hallazgos{reviewData ? ` (${reviewData.summary.findings})` : ""}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "suppliers"}
            className={tab === "suppliers" ? "active" : ""}
            onClick={() => setTab("suppliers")}
          >
            Proveedores{suppliersData ? ` (${suppliersData.suppliers.length})` : ""}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "export"}
            className={tab === "export" ? "active" : ""}
            onClick={() => setTab("export")}
          >
            Exportar
          </button>
        </div>

        {busy && tab !== "export" && <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>Cargando…</p>}

        {tab === "findings" && reviewData && <FindingsView data={reviewData} />}
        {tab === "suppliers" && suppliersData && <SuppliersView data={suppliersData} />}
        {tab === "export" && (
          <div className="stack">
            <p>
              Libro de compras con una fila por documento: tipo, folio, fecha, RUT emisor, razón social, exento, neto,
              IVA, total y documento. Usa los filtros de arriba. Los textos que parecen fórmulas se exportan como texto.
            </p>
            {bookScope && <PurchaseBookNotice scope={bookScope} />}
            <div className="toolbar">
              <button type="button" disabled={busy || !orgId} onClick={() => void download("csv")}>
                Descargar CSV
              </button>
              <button
                type="button"
                className="btn-secondary"
                disabled={busy || !orgId}
                onClick={() => void download("xlsx")}
              >
                Descargar Excel (XLSX)
              </button>
            </div>
          </div>
        )}
      </section>
    </AppShell>
  );
}

function PurchaseBookNotice({ scope }: { scope: PurchaseBookScope }) {
  if (!scope.own_rut_configured) {
    return (
      <AlertBanner tone="warn">
        La organización no tiene su RUT guardado, así que el libro de compras incluye todos los documentos tributarios
        ({scope.documents_included}), también los que no recibió. Un dueño o administrador puede guardarlo en{" "}
        <Link href="/settings">Configuración</Link> para incluir solo los documentos recibidos por ese RUT.
      </AlertBanner>
    );
  }
  const { receptor_mismatch, receptor_missing, receptor_invalid } = scope.excluded;
  const notOwnPurchase = scope.excluded.purchase_invoice_not_own ?? 0;
  const left = receptor_mismatch + receptor_missing + receptor_invalid + notOwnPurchase;
  return (
    <AlertBanner tone={left > 0 ? "neutral" : "ok"}>
      Libro de compras de la organización con RUT {scope.own_rut}: {scope.documents_included} de{" "}
      {scope.documents_reviewed} documento(s) tributario(s) lo tienen como receptor.
      {left > 0 && (
        <>
          {" "}
          Quedan fuera {left}:
          {receptor_mismatch > 0 && ` ${receptor_mismatch} con otro RUT receptor;`}
          {receptor_missing > 0 && ` ${receptor_missing} sin RUT receptor extraído;`}
          {notOwnPurchase > 0 && ` ${notOwnPurchase} factura(s) de compra no emitidas por tu RUT;`}
          {receptor_invalid > 0 && ` ${receptor_invalid} con un RUT receptor que no es válido;`} revísalos en
          Hallazgos o en cada documento.
        </>
      )}
    </AlertBanner>
  );
}

function FindingsView({ data }: { data: ReviewResult }) {
  if (data.documents_reviewed === 0) {
    return (
      <EmptyState
        title="Sin documentos tributarios"
        description="No hay documentos procesados con datos de DTE (tipo, RUT, neto, IVA o exento) para estos filtros."
      />
    );
  }
  return (
    <div className="stack">
      <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>
        {data.documents_reviewed} documento(s) revisado(s) · {data.summary.findings} hallazgo(s) ·{" "}
        {data.summary.not_evaluable} chequeo(s) no evaluable(s)
      </p>
      {data.findings.length === 0 ? (
        <AlertBanner tone="ok">No se encontraron hallazgos en los chequeos que se pudieron evaluar.</AlertBanner>
      ) : (
        <ul className="clean-list">
          {data.findings.map((finding, idx) => (
            <li key={`${finding.type}-${idx}`} style={{ display: "block" }}>
              <div className="toolbar">
                <Badge tone={severityTone(finding.severity)}>{FINDING_LABELS[finding.type] ?? finding.type}</Badge>
                <strong>{finding.message}</strong>
              </div>
              {finding.documents.map((doc) => (
                <div key={doc.document_id} className="page-card" style={{ marginTop: 8 }}>
                  <Link href={`/documents/${encodeURIComponent(doc.document_id)}`}>{doc.filename}</Link>
                  <ul style={{ margin: "6px 0 0", paddingLeft: 18, fontSize: 13 }}>
                    {doc.evidence.map((ev) => (
                      <li key={`${ev.role}-${ev.field}`}>
                        <span>
                          {ev.label}: <strong>{shownValue(ev.value)}</strong>
                          {ev.page !== null && (
                            <>
                              {" · "}
                              <Link
                                href={`/documents/${encodeURIComponent(doc.document_id)}?page=${ev.page}`}
                              >
                                p. {ev.page}
                              </Link>
                            </>
                          )}
                        </span>
                        {ev.snippet && (
                          <blockquote style={{ margin: "2px 0 4px", color: "var(--ink-secondary)" }}>
                            «{ev.snippet}»
                          </blockquote>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </li>
          ))}
        </ul>
      )}
      {data.not_evaluable.length > 0 && (
        <details>
          <summary>No evaluables ({data.not_evaluable.length}): faltan valores o su respaldo en el documento</summary>
          <ul className="clean-list" style={{ marginTop: 8 }}>
            {data.not_evaluable.map((item, idx) => (
              <li key={`${item.document_id}-${item.check}-${idx}`}>
                <span>
                  <Link href={`/documents/${encodeURIComponent(item.document_id)}`}>{item.filename}</Link> ·{" "}
                  {CHECK_LABELS[item.check] ?? item.check}: {item.reason}
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

function SuppliersView({ data }: { data: SuppliersResult }) {
  if (data.suppliers.length === 0) {
    return (
      <EmptyState
        title="Sin proveedores"
        description="Ningún documento de estos filtros trae un RUT de emisor válido."
      />
    );
  }
  return (
    <div className="stack">
      <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>
        Las notas de crédito restan. Los montos que faltan en un documento se cuentan aparte, no se suponen.
        {data.documents_without_valid_issuer_rut > 0 &&
          ` ${data.documents_without_valid_issuer_rut} documento(s) sin RUT de emisor válido no se agrupan.`}
        {(data.documents_foreign_currency ?? 0) > 0 &&
          ` ${data.documents_foreign_currency} documento(s) en otra moneda no suman a los montos en pesos; se muestran aparte, sin convertir.`}
      </p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>RUT emisor</th>
              <th>Razón social</th>
              <th>Documentos</th>
              <th>Neto</th>
              <th>IVA</th>
              <th>Exento</th>
              <th>Total</th>
              <th>Período</th>
            </tr>
          </thead>
          <tbody>
            {data.suppliers.map((s) => {
              const missing = Object.entries(s.missing)
                .filter(([, n]) => n > 0)
                .map(([role, n]) => `${role}: ${n}`)
                .join(", ");
              const foreign = Object.entries(s.foreign_currency ?? {})
                .map(([currency, f]) => `${f.documents} en ${currency} (total ${f.total.toLocaleString("es-CL")} ${currency})`)
                .join("; ");
              return (
                <tr key={s.emisor_rut}>
                  <td className="tabular">{s.emisor_rut}</td>
                  <td>{s.razon_social ?? "—"}</td>
                  <td className="tabular">
                    {s.documents}
                    {s.credit_notes > 0 && ` (${s.credit_notes} NC)`}
                    {foreign && (
                      <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>Otra moneda: {foreign}</div>
                    )}
                  </td>
                  <td className="tabular">{formatCLP(s.neto)}</td>
                  <td className="tabular">{formatCLP(s.iva)}</td>
                  <td className="tabular">{formatCLP(s.exento)}</td>
                  <td className="tabular" title={missing ? `Montos faltantes: ${missing}` : undefined}>
                    {formatCLP(s.total)}
                    {missing && " *"}
                  </td>
                  <td>
                    {s.date_from ? `${formatDateCL(s.date_from)} – ${formatDateCL(s.date_to)}` : "—"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { formatDateTimeCL, formatNumberCL } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";

type ReviewItem = {
  document_id: string;
  filename: string;
  run_id: string;
  issue_count: number;
  flagged_fields: string[];
  created_at: string;
};

export default function ReviewPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [items, setItems] = useState<ReviewItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api("/api/v1/auth/me").then(async (res) => {
      if (res.ok) {
        const me = (await res.json()) as { email?: string };
        if (me.email) setUserEmail(me.email);
      }
    });
  }, []);

  const load = useCallback(async () => {
    if (!orgId) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api(`/api/v1/review/queue?organization_id=${orgId}`);
      if (!res.ok) {
        setError("No se pudo cargar la bandeja de revisión humana.");
        return;
      }
      setItems((await res.json()) as ReviewItem[]);
    } finally {
      setLoading(false);
    }
  }, [orgId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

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

  return (
    <AppShell current="review" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Control de calidad"
        title="Bandeja de revisión humana"
        description="Documentos con campos de baja lectura OCR, validaciones de esquema observadas o datos que requieren confirmación explícita antes de aprobarse."
        actions={
          <button type="button" className="btn-secondary" onClick={() => void load()}>
            Actualizar bandeja
          </button>
        }
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}

      <section className="panel stack">
        <div className="section-head">
          <h2>Documentos en espera</h2>
          <Badge tone={items.length > 0 ? "warn" : "ok"}>
            {formatNumberCL(items.length)} pendiente(s)
          </Badge>
        </div>

        {loading ? (
          <p>Cargando revisiones...</p>
        ) : items.length === 0 ? (
          <EmptyState
            title="Bandeja al día"
            description="Todos los documentos extraídos tienen sus campos aprobados o no presentaron observaciones."
            action={
              <Link href="/documents" className="btn btn-secondary">
                Ir a documentos
              </Link>
            }
          />
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Documento</th>
                  <th>Campos observados</th>
                  <th>Observaciones</th>
                  <th>Fecha extracción</th>
                  <th>Acción</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.document_id}>
                    <td>
                      <Link
                        href={`/documents/${item.document_id}`}
                        style={{ color: "var(--accent)", fontWeight: 500 }}
                      >
                        {item.filename}
                      </Link>
                    </td>
                    <td>
                      {item.flagged_fields.length > 0 ? (
                        <div className="chip-list">
                          {item.flagged_fields.map((f) => (
                            <span key={f} className="badge warn">
                              {f}
                            </span>
                          ))}
                        </div>
                      ) : (
                        "Revisión general"
                      )}
                    </td>
                    <td className="tabular">{formatNumberCL(item.issue_count)}</td>
                    <td>{formatDateTimeCL(item.created_at)}</td>
                    <td>
                      <Link href={`/documents/${item.document_id}`} className="btn btn-sm">
                        Revisar y aprobar
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </AppShell>
  );
}

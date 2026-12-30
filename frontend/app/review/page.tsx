"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { count } from "../../lib/fieldLabels";
import { formatDateTimeCL } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import DoubtfulFields from "./DoubtfulFields";
import "./review.css";

/** GET /review/queue answers with the oldest 100 at most. */
const QUEUE_LIMIT = 100;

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
        setError("No se pudo cargar lo que falta por revisar. Prueba con «Actualizar» en un momento.");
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
          <p>Entra a tu cuenta para ver lo que falta por revisar.</p>
          <Link href="/login" className="btn">
            Iniciar sesión
          </Link>
        </div>
      </div>
    );
  }

  const refresh = (
    <button type="button" className="btn-ghost" onClick={() => void load()}>
      Actualizar
    </button>
  );

  return (
    <AppShell current="review" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        title="Por revisar"
        description={
          items.length > 0
            ? "DocuMind no quedó seguro de estos datos. Abre cada documento, compáralos con la página, corrige lo que esté mal y apruébalo."
            : undefined
        }
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}

      {loading && items.length === 0 ? (
        <p>Buscando lo que falta por revisar</p>
      ) : items.length === 0 ? (
        error ? (
          refresh
        ) : (
          <EmptyState
            title="No queda nada por revisar"
            description="Cuando llegue un documento con un dato que no se leyó bien, va a aparecer aquí."
            action={
              <div className="toolbar review-empty">
                <Link href="/documents" className="btn btn-secondary">
                  Ver los documentos
                </Link>
                {refresh}
              </div>
            }
          />
        )
      ) : (
        <section className="review-queue" aria-label="Documentos por revisar">
          <div className="section-head">
            <h2>
              {items.length >= QUEUE_LIMIT
                ? `Los ${QUEUE_LIMIT} que llevan más tiempo esperando`
                : count(items.length, "documento", "documentos")}
            </h2>
            {refresh}
          </div>
          {items.length > 1 && items.length < QUEUE_LIMIT && (
            <p className="quiet">El primero es el que lleva más tiempo esperando.</p>
          )}
          <ul className="review-rows">
            {items.map((item) => (
              <li key={item.document_id}>
                <Link href={`/documents/${item.document_id}`} className="review-name">
                  {item.filename}
                </Link>
                <DoubtfulFields fields={item.flagged_fields} issues={item.issue_count} />
                <span className="review-since">Leído el {formatDateTimeCL(item.created_at)}</span>
                <Link
                  href={`/documents/${item.document_id}`}
                  className="btn btn-secondary btn-sm"
                  aria-label={`Revisar ${item.filename}`}
                >
                  Revisar
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
    </AppShell>
  );
}

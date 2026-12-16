"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { useWorkspace } from "../../lib/workspace";

type PolicySummary = {
  framework?: string;
  law_reference?: string;
  effective_date?: string;
  retention_days?: Record<string, number>;
  controls?: Record<string, boolean | string>;
};

export default function PrivacyPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [policy, setPolicy] = useState<PolicySummary | null>(null);
  const [confirmErase, setConfirmErase] = useState(false);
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

  const load = useCallback(async () => {
    if (!orgId) return;
    const res = await api(`/api/v1/privacy/policy-summary?organization_id=${orgId}`);
    if (res.ok) setPolicy((await res.json()) as PolicySummary);
  }, [orgId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function downloadJson() {
    if (!orgId) return;
    setError(null);
    setNotice(null);
    const res = await api(`/api/v1/privacy/me/export?organization_id=${orgId}`);
    if (!res.ok) {
      setError("No se pudo exportar tu información en formato JSON.");
      return;
    }
    const data = (await res.json()) as { export_version?: string };
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `docmind-privacidad-${orgId}.json`;
    a.click();
    URL.revokeObjectURL(url);
    setNotice(`Datos exportados en JSON (${data.export_version ?? "cl-21719-v1"}).`);
  }

  async function eraseHistory() {
    if (!orgId) return;
    setError(null);
    setNotice(null);
    const res = await api(`/api/v1/privacy/me/history?organization_id=${orgId}`, {
      method: "DELETE",
    });
    if (!res.ok) {
      setError("No fue posible eliminar tu historial de consultas y conversaciones.");
      return;
    }
    const body = (await res.json().catch(() => ({}))) as {
      query_history_deleted?: number;
      conversations_deleted?: number;
    };
    setConfirmErase(false);
    setNotice(
      `Eliminados ${body.query_history_deleted ?? 0} registro(s) de consultas y ${body.conversations_deleted ?? 0} conversación(es).`,
    );
  }

  if (ready && !authenticated) {
    return (
      <div>
        <header className="public-header">
          <div className="public-nav">
            <Link href="/" className="brand-mark">
              <span className="brand-seal">D</span>
              <span>DocMind AI</span>
            </Link>
            <Link href="/login" className="btn">
              Iniciar sesión para gestionar derechos de privacidad
            </Link>
          </div>
        </header>

        <main className="public-main stack">
          <section className="hero-block">
            <p className="eyebrow">Marco normativo Chile</p>
            <h1>Privacidad y derechos ARCOP</h1>
            <p>
              DocMind AI opera bajo controles técnicos alineados con la Ley N° 19.628 vigente y preparados
              para la Ley N° 21.719 (entrada en vigencia diferida al 15 de octubre de 2027 según Ley N° 21.855).
              Estos controles técnicos no constituyen certificación ni asesoría jurídica.
            </p>
            <div className="toolbar" style={{ marginTop: 18 }}>
              <Link href="/login" className="btn">
                Iniciar sesión para gestionar derechos de privacidad
              </Link>
            </div>
          </section>
        </main>
      </div>
    );
  }

  return (
    <AppShell current="privacy" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Cumplimiento Chile · Datos personales"
        title="Privacidad y derechos ARCOP"
        description="Marco operativo alineado con la Ley N° 19.628 vigente y la Ley N° 21.719 (entrada en vigencia diferida al 15 de octubre de 2027 según Ley N° 21.855)."
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
      {notice && (
        <div style={{ marginBottom: 14 }}>
          <AlertBanner tone="ok">{notice}</AlertBanner>
        </div>
      )}

      <div className="grid-2">
        <section className="panel stack">
          <div className="section-head">
            <h2>Postura de privacidad de la organización</h2>
            <Badge tone="accent">Borrador técnico</Badge>
          </div>
          <p style={{ fontSize: 13 }}>
            Estos controles técnicos apoyan el cumplimiento, pero no constituyen asesoría ni certificación jurídica.
            Los documentos contractuales y el DPA deben ser revisados por un abogado antes del lanzamiento comercial.
          </p>
          {policy && (
            <div className="page-card">
              <pre style={{ marginTop: 0 }}>{JSON.stringify(policy, null, 2)}</pre>
            </div>
          )}
        </section>

        <section className="panel stack">
          <h2>Controles de autoservicio ARCOP</h2>
          <p style={{ fontSize: 13 }}>
            Descarga en formato JSON tus membresías, historial de consultas, conversaciones cifradas descifradas y registros de actividad propios.
          </p>
          <div className="toolbar">
            <button type="button" onClick={() => void downloadJson()} disabled={!orgId}>
              Descargar mis datos (JSON)
            </button>
          </div>

          <div style={{ borderTop: "1px solid var(--border-subtle)", paddingTop: 14 }} className="stack">
            <h3 style={{ fontSize: 14 }}>Derecho de supresión de historial conversacional</h3>
            <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>
              Elimina permanentemente tus consultas, conversaciones y memoria semántica dentro de la organización activa.
            </p>
            {!confirmErase ? (
              <div>
                <button
                  type="button"
                  className="btn-secondary"
                  style={{ color: "var(--danger)" }}
                  onClick={() => setConfirmErase(true)}
                >
                  Eliminar mi historial y conversaciones
                </button>
              </div>
            ) : (
              <div className="toolbar">
                <button type="button" className="btn-danger" onClick={() => void eraseHistory()}>
                  Confirmar eliminación permanente
                </button>
                <button type="button" className="btn-secondary" onClick={() => setConfirmErase(false)}>
                  Cancelar
                </button>
              </div>
            )}
          </div>
        </section>
      </div>
    </AppShell>
  );
}

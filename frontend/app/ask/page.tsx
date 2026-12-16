"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { useWorkspace } from "../../lib/workspace";

type Citation = {
  document_id: string;
  document?: string;
  filename?: string;
  page?: number;
  page_number?: number;
  excerpt?: string;
  snippet?: string;
};

type AskResponse = {
  answer: string;
  abstained: boolean;
  citations: Citation[];
  conflicts?: Array<{ topic: string; description: string }>;
};

export default function AskPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState<AskResponse | null>(null);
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

  const submit = useCallback(
    async (e: FormEvent) => {
      e.preventDefault();
      if (!orgId || !question.trim()) return;
      setError(null);
      setBusy(true);
      try {
        const res = await api(`/api/v1/ask?organization_id=${orgId}`, {
          method: "POST",
          body: JSON.stringify({ question: question.trim(), top_k: 6 }),
        });
        if (!res.ok) {
          const body = (await res.json().catch(() => ({}))) as { detail?: string };
          setError(body.detail || "No se pudo ejecutar la consulta.");
          return;
        }
        setResult((await res.json()) as AskResponse);
      } finally {
        setBusy(false);
      }
    },
    [orgId, question],
  );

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
    <AppShell current="assistant" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Consulta directa"
        title="Búsqueda y respuesta con citas"
        description="Consulta puntual sobre los documentos autorizados. Para conversaciones completas y herramientas avanzadas usa DocMind Assistant."
        actions={
          <Link href="/assistant" className="btn">
            Ir a DocMind Assistant
          </Link>
        }
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}

      <div className="stack">
        <section className="panel">
          <form onSubmit={submit}>
            <label>
              Pregunta sobre tus documentos
              <textarea
                rows={3}
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder="Ej. ¿Cuál es el plazo de pago y vigencia establecidos en el contrato?"
                required
              />
            </label>
            <div className="toolbar">
              <button type="submit" disabled={busy || !orgId || !question.trim()}>
                {busy ? "Consultando..." : "Consultar documentos"}
              </button>
            </div>
          </form>
        </section>

        {result && (
          <section className="panel stack">
            <div className="section-head">
              <h2>Respuesta fundamentada</h2>
              <Badge tone={result.abstained ? "warn" : "ok"}>
                {result.abstained ? "Evidencia insuficiente" : "Con respaldo documental"}
              </Badge>
            </div>
            <p style={{ whiteSpace: "pre-wrap", color: "var(--ink-primary)" }}>{result.answer}</p>

            {result.citations.length > 0 && (
              <div className="stack">
                <h3 style={{ fontSize: 13.5 }}>Fuentes citadas</h3>
                {result.citations.map((c, idx) => {
                  const docName = c.document || c.filename || "Documento";
                  const pageNum = c.page ?? c.page_number ?? 1;
                  const quoteText = c.excerpt || c.snippet || "";
                  return (
                    <blockquote key={`${c.document_id}-${idx}`} className="citation-quote">
                      <div className="toolbar" style={{ justifyContent: "space-between", marginBottom: 4 }}>
                        <Link
                          href={`/documents/${c.document_id}?page=${pageNum}`}
                          style={{ color: "var(--accent)", fontWeight: 600 }}
                        >
                          {docName}, p.{pageNum}
                        </Link>
                        <span>fragmento {idx + 1}</span>
                      </div>
                      <div>{quoteText}</div>
                    </blockquote>
                  );
                })}
              </div>
            )}
          </section>
        )}
      </div>
    </AppShell>
  );
}

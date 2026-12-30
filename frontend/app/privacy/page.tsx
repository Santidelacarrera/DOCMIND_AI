"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import Brand from "../../components/Brand";
import { AlertBanner, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { APP_NAME } from "../../lib/brand";
import { count } from "../../lib/fieldLabels";
import { useWorkspace } from "../../lib/workspace";
import "./privacy.css";

type PolicySummary = {
  llm_provider?: string;
  antivirus_provider?: string;
  conversations_encrypted_at_rest?: boolean;
  voice_audio_retained?: boolean;
  third_party_ai_transfer_warning?: boolean;
  retention?: {
    deleted_documents_days?: number;
    live_documents_days?: number;
    conversations_days?: number;
    agent_plans_days?: number;
    automation_runs_days?: number;
  };
};

const AI_SERVICES: Record<string, string> = {
  gemini: "Google AI Studio (Gemini)",
  vertex: "Google Cloud (Vertex AI)",
  openai: "OpenAI",
  rules: "Ninguno: se lee con reglas, sin IA",
  mock: "El de prueba, sin un servicio de IA contratado",
};

const ANTIVIRUS = "Antivirus al subir archivos";

const days = (n: number) => count(n, "día", "días");

/** Always in view; the other lines wait in the fold, unless they say that a protection is off. */
const FIRST = ["Tus documentos", "Documentos eliminados", "Conversaciones con el asistente", "Servicio de IA"];

/** The organization's settings, one line each, as someone in the office would ask about them. */
function policyLines(p: PolicySummary): Array<[string, string]> {
  const r = p.retention ?? {};
  const lines: Array<[string, string | undefined]> = [
    [
      "Tus documentos",
      r.live_documents_days === undefined
        ? undefined
        : r.live_documents_days > 0
          ? `Se eliminan solos ${days(r.live_documents_days)} después de subirlos`
          : "Se guardan hasta que alguien los elimine",
    ],
    [
      "Documentos eliminados",
      r.deleted_documents_days === undefined
        ? undefined
        : r.deleted_documents_days > 0
          ? `Se borran del todo a los ${days(r.deleted_documents_days)}`
          : "Se borran del todo en la siguiente limpieza",
    ],
    [
      "Conversaciones con el asistente",
      p.conversations_encrypted_at_rest === false
        ? "No se guardan: no está puesta la clave para cifrarlas"
        : r.conversations_days === undefined
          ? undefined
          : `Se guardan cifradas y se borran tras ${days(r.conversations_days)} sin uso`,
    ],
    [
      "Planes del asistente",
      r.agent_plans_days === undefined ? undefined : `Se borran a los ${days(r.agent_plans_days)}`,
    ],
    [
      "Historial de las reglas",
      r.automation_runs_days === undefined ? undefined : `Se borra a los ${days(r.automation_runs_days)}`,
    ],
    ["Audio de lo que dictas", p.voice_audio_retained === false ? "No se guarda" : undefined],
    ["Servicio de IA", p.llm_provider && (AI_SERVICES[p.llm_provider] ?? p.llm_provider)],
    [
      ANTIVIRUS,
      p.antivirus_provider && (p.antivirus_provider === "disabled" ? "No está activado" : `Sí, con ${p.antivirus_provider === "clamav" ? "ClamAV" : p.antivirus_provider}`),
    ],
  ];
  return lines.filter((line): line is [string, string] => Boolean(line[1]));
}

function PolicyLines({ lines }: { lines: Array<[string, string]> }) {
  return (
    <dl className="privacy-lines">
      {lines.map(([name, value]) => (
        <div key={name}>
          <dt>{name}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export default function PrivacyPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [policy, setPolicy] = useState<PolicySummary | null>(null);
  const [policyFailed, setPolicyFailed] = useState(false);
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
    setPolicyFailed(!res.ok);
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
      setError("No se pudo preparar tu copia. Prueba de nuevo en un momento.");
      return;
    }
    const data = (await res.json()) as { schema_version?: string };
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `docmind-privacidad-${orgId}.json`;
    a.click();
    URL.revokeObjectURL(url);
    setNotice(`Copia descargada${data.schema_version ? ` (formato ${data.schema_version})` : ""}.`);
  }

  async function eraseHistory() {
    if (!orgId) return;
    setError(null);
    setNotice(null);
    const res = await api(`/api/v1/privacy/me/history?organization_id=${orgId}`, {
      method: "DELETE",
    });
    if (!res.ok) {
      setError("No se pudo borrar tu historial. Prueba de nuevo en un momento.");
      return;
    }
    const body = (await res.json().catch(() => ({}))) as {
      queries_deleted?: number;
      conversations_deleted?: number;
    };
    setConfirmErase(false);
    setNotice(
      `Historial borrado: ${count(body.queries_deleted ?? 0, "consulta", "consultas")} y ${count(body.conversations_deleted ?? 0, "conversación", "conversaciones")}.`,
    );
  }

  if (ready && !authenticated) {
    return (
      <div>
        <header className="public-header">
          <div className="public-nav">
            <Brand href="/" />
            <Link href="/login" className="btn btn-secondary">
              Iniciar sesión
            </Link>
          </div>
        </header>

        <main className="public-main">
          <section className="hero-block">
            <h1>Privacidad y derechos ARCOP</h1>
            <div className="privacy-text">
              <p>
                {APP_NAME} opera bajo controles técnicos alineados con la Ley N° 19.628 vigente y preparados para la Ley
                N° 21.719 (entrada en vigencia diferida al 15 de octubre de 2027 según Ley N° 21.855).
              </p>
              <p>Estos controles técnicos no constituyen certificación ni asesoría jurídica.</p>
            </div>
            <Link href="/login?next=/privacy" className="btn">
              Iniciar sesión para ver o borrar tus datos
            </Link>
          </section>
        </main>
      </div>
    );
  }

  const orgName = orgs.find((o) => o.id === orgId)?.name;
  const lines = policy ? policyLines(policy) : [];
  const inView = ([name]: [string, string]) =>
    FIRST.includes(name) || (name === ANTIVIRUS && policy?.antivirus_provider === "disabled");

  return (
    <AppShell current="privacy" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader title="Privacidad" />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
      {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}

      <div className="stack">
        <section className="panel">
          <div className="section-head">
            <h2>Tus derechos ARCOP</h2>
          </div>
          <div className="privacy-rights">
            <div>
              <button type="button" onClick={() => void downloadJson()} disabled={!orgId}>
                Descargar mis datos (JSON)
              </button>
              <details className="privacy-fold">
                <summary>Qué trae el archivo</summary>
                <p>
                  Tu cuenta y tu rol, la lista de documentos que puedes ver, tus consultas, tus conversaciones ya
                  descifradas, los planes que le pediste al asistente, lo que recuerda de ti y el registro de lo que
                  hiciste. Está en JSON: se abre con cualquier editor de texto.
                </p>
              </details>
            </div>

            <div>
              {!confirmErase ? (
                <button type="button" className="btn-secondary privacy-erase" onClick={() => setConfirmErase(true)}>
                  Borrar mi historial
                </button>
              ) : (
                <div className="privacy-confirm">
                  <p>
                    Es tu derecho de supresión. Se borran tus consultas, tus conversaciones, tus opiniones sobre las
                    respuestas, los planes que le pediste al asistente y lo que recuerda de ti
                    {orgName ? ` en ${orgName}` : ""}. Los documentos no se tocan.
                  </p>
                  <p>
                    <strong>Una vez borrado, no se puede recuperar.</strong>
                  </p>
                  <div className="toolbar">
                    <button type="button" className="btn-danger" onClick={() => void eraseHistory()}>
                      Sí, borrar para siempre
                    </button>
                    <button type="button" className="btn-secondary" onClick={() => setConfirmErase(false)}>
                      Mejor no
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
        </section>

        <section className="panel">
          <div className="section-head">
            <h2>Cómo se cuidan los datos de tu empresa</h2>
          </div>
          {policy ? (
            <>
              <PolicyLines lines={lines.filter(inView)} />
              {policy.third_party_ai_transfer_warning && (
                <div className="alert warn privacy-warning" role="note">
                  <p>
                    <strong>Google AI Studio sirve para datos de prueba.</strong> Antes de procesar datos personales
                    confidenciales de clientes hay que cambiar a Vertex AI, con un DPA firmado con Google Cloud, según la
                    Ley N° 19.628 y la Ley N° 21.719 / 21.855.
                  </p>
                </div>
              )}
              <details className="privacy-fold">
                <summary>Ver el resto</summary>
                <PolicyLines lines={lines.filter((line) => !inView(line))} />
                <details className="privacy-fold">
                  <summary>Configuración completa (JSON)</summary>
                  <pre tabIndex={0} aria-label="Configuración de privacidad en JSON">
                    {JSON.stringify(policy, null, 2)}
                  </pre>
                </details>
              </details>
            </>
          ) : (
            <p className="privacy-text">
              {policyFailed
                ? "No pudimos traer la configuración. Vuelve a cargar la página en un momento."
                : "Buscando la configuración"}
            </p>
          )}
        </section>

        <section className="panel">
          <div className="section-head">
            <h2>Las leyes y los contratos</h2>
          </div>
          <div className="privacy-text">
            <p>
              Esto es un borrador técnico. Estos controles técnicos apoyan el cumplimiento, pero no constituyen asesoría ni
              certificación jurídica. Los documentos contractuales y el DPA deben ser revisados por un abogado antes del
              lanzamiento comercial.
            </p>
            <details className="privacy-fold">
              <summary>Con qué leyes se alinea</summary>
              <p>
                Marco operativo alineado con la Ley N° 19.628 vigente y la Ley N° 21.719 (entrada en vigencia diferida al
                15 de octubre de 2027 según Ley N° 21.855).
              </p>
            </details>
          </div>
        </section>
      </div>
    </AppShell>
  );
}
